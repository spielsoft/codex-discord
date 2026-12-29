"""Discord gateway and message-bound controls for one bot and its private channels."""

import asyncio
import logging
import time

import aiohttp
import discord
from websockets.exceptions import WebSocketException

from .codex import BridgeError
from .session import SECRET
from .storage import identify_delay

log = logging.getLogger(__name__)
# Keep useful warnings (e.g. interaction endpoint conflicts) for this text-only bot.
logging.getLogger("discord.client").addFilter(
    lambda record: "voice will NOT be supported" not in record.getMessage()
)


class DiscordDisconnected(BridgeError):
    """Reverify the route, never replay the failed operation."""


async def rest(request, binding=None):
    try:
        return await request
    except (aiohttp.ClientError, OSError, discord.HTTPException, RuntimeError) as exc:
        if isinstance(exc, RuntimeError) and str(exc) != "Session is closed":
            raise
        if isinstance(exc, discord.HTTPException) and exc.status < 500:
            raise
        if binding is not None:
            if binding.failed.is_set() and not binding.disconnected:
                raise BridgeError(
                    "Discord route revoked. Check permissions and queue."
                ) from None
            binding.disconnected = True
        raise DiscordDisconnected(
            "Discord unavailable. Check message delivery locally."
        ) from None


def check_access(target, guilds, *, allow_public_probe):
    me = target.guild.me
    if me is None:
        raise BridgeError("Bot membership unavailable.")
    perms = target.permissions_for(me)
    if perms.administrator or not (perms.view_channel and perms.send_messages):
        raise BridgeError("Use View Channel and Send Messages without Administrator.")
    if (
        not allow_public_probe
        and target.permissions_for(target.guild.default_role).view_channel
    ):
        raise BridgeError(
            "Channel visible to @everyone. Use a dedicated private channel."
        )
    extra = [
        str(channel.id)
        for channel in target.guild.channels
        if channel.id != target.id
        and not isinstance(channel, discord.CategoryChannel)
        and channel.permissions_for(me).view_channel
    ]
    if extra or len(guilds) > 1:
        return (
            "Bot has access outside this route. "
            f"Other visible channels: {', '.join(extra) or 'none'}; "
            f"other servers: {len(guilds) - 1}. Review Discord permissions before sharing."
        )
    return ""


class Card(discord.ui.View):
    def __init__(self, route, text, decide, deny, binding=None):
        super().__init__(timeout=300)
        self.binding = binding
        self.route, self.text, self.decide = route, text, decide
        self.expires = time.monotonic() + 300
        self.sent = False
        self.closed = False
        self.deny = deny
        if deny == "cancel":
            self.decline.label = "Reject and stop turn"
        if decide is None:
            self.clear_items()

    async def close(self, status):
        if self.closed:
            return
        self.closed = True
        self.stop()
        if self.binding and not self.binding.online:
            return
        try:
            await rest(
                self.message.edit(content=self.text + "\n**" + status + "**", view=None)
            )
        except (discord.HTTPException, DiscordDisconnected):
            # An edit is cosmetic. Never mask the reason for stopping the route.
            log.warning("Could not remove expired buttons. Decisions remain disabled.")

    async def on_timeout(self):
        await self.close("Discord controls expired. Check locally.")

    async def choose(self, interaction, decision):
        allowed = (
            not self.closed
            and (not self.binding or self.binding.online)
            and self.decide
            and time.monotonic() < self.expires
            and interaction.message
            and interaction.message.id == self.message.id
            and not interaction.user.bot
            and self.route.permits(
                interaction.guild_id, interaction.channel_id, interaction.user.id
            )
        )
        if not allowed:
            await interaction.response.send_message("Not available.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            sent = (
                not self.closed
                and (not self.binding or self.binding.online)
                and time.monotonic() < self.expires
                and await self.decide(self, decision)
            )
            note = (
                "Sent to Codex. Wait for resolution." if sent else "No longer pending."
            )
        except (BridgeError, OSError, WebSocketException):
            note = "Decision unconfirmed. Check locally."
        await interaction.followup.send(note, ephemeral=True)

    @discord.ui.button(label="Approve once", style=discord.ButtonStyle.primary)
    async def approve(self, interaction, _button):
        await self.choose(interaction, "accept")

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction, _button):
        await self.choose(interaction, self.deny)


class Gateway(discord.Client):
    def __init__(self, bot, *, state):
        super().__init__(
            intents=discord.Intents(
                guilds=True, guild_messages=True, message_content=True
            ),
            allowed_mentions=discord.AllowedMentions.none(),
            max_messages=None,
        )
        self.bot_id = bot
        self.state_directory = state
        self.channels = {}
        self.disconnected = asyncio.Event()
        self.ready = asyncio.Event()
        self.suspension = None
        self.login_error = None

    async def on_ready(self):
        # READY replaces cached objects. Finish all checks before releasing queues.
        self.recheck()
        self.cancel_suspension()
        self.ready.set()

    async def on_resumed(self):
        await self.on_ready()

    def cancel_suspension(self):
        if self.suspension:
            self.suspension.cancel()
            self.suspension = None

    def expire_suspension(self):
        for binding in self.channels.values():
            binding.failure_reason = "Discord did not resume within five minutes."
            binding.failed.set()

    async def before_identify_hook(self, shard_id, *, initial=False):
        if self.user is None or self.user.id != self.bot_id:
            raise BridgeError("Token does not match the specified Discord bot.")
        # Other managers can claim the next slot while we sleep.
        while True:
            delay = await asyncio.to_thread(
                identify_delay, self.state_directory, self.user.id
            )
            if not delay:
                return
            await asyncio.sleep(delay)

    async def on_message(self, message):
        binding = self.channels.get(message.channel.id)
        if binding:
            await binding.on_message(message)

    def disconnect_routes(self):
        self.cancel_suspension()
        self.ready.clear()
        self.disconnected.set()
        for binding in self.channels.values():
            if not binding.failed.is_set():
                binding.disconnected = True
            binding.failed.set()

    async def on_disconnect(self):
        # discord.py can resume this same client; Link handles terminal exits.
        if self.ready.is_set():
            self.ready.clear()
            self.suspension = asyncio.get_running_loop().call_later(
                300, self.expire_suspension
            )

    async def on_guild_channel_update(self, _before, _after):
        self.recheck()

    def recheck(self):
        for binding in self.channels.values():
            if hasattr(binding, "target"):
                try:
                    previous = binding.warning
                    binding.reverify()
                    if binding.warning and binding.warning != previous:
                        log.warning("%s", binding.warning)
                except BridgeError as exc:
                    binding.failure_reason = str(exc)
                    binding.failed.set()

    async def on_guild_channel_create(self, _channel):
        self.recheck()

    async def on_guild_join(self, _guild):
        self.recheck()

    async def on_guild_unavailable(self, guild):
        # Guild outages don't necessarily disconnect the Gateway. We can no
        # longer verify the channel, even if the cached object is still there.
        for binding in self.channels.values():
            if binding.expected[1] == guild.id:
                binding.failure_reason = (
                    "Discord server unavailable. Verify the pairing again."
                )
                binding.failed.set()

    async def on_guild_available(self, _guild):
        self.recheck()

    async def on_guild_role_update(self, _before, _after):
        self.recheck()

    async def on_guild_role_delete(self, _role):
        self.recheck()

    async def on_member_update(self, _before, after):
        if after.id == self.bot_id:
            self.recheck()

    async def on_guild_channel_delete(self, channel):
        if channel.id in self.channels:
            self.channels[channel.id].failed.set()

    async def on_guild_remove(self, guild):
        for binding in self.channels.values():
            if binding.expected[1] == guild.id:
                binding.failed.set()

    async def on_error(self, event, *_args, **_kwargs):
        log.error("Discord event failed: %s", event)
        for binding in self.channels.values():
            binding.failed.set()


class Binding:
    """All mutable delivery and approval state belongs to one channel."""

    def __init__(self, gateway, guild, channel):
        self.gateway = gateway
        self.expected = (gateway.bot_id, guild, channel)
        self.route = None
        self.inbox = None
        self.failed = asyncio.Event()
        self.failure_reason = None
        self.disconnected = False
        self.warning = ""
        self.snapshot = None
        self.unconfirmed = False

    @property
    def online(self):
        return self.gateway.ready.is_set() and not self.failed.is_set()

    def report(self, message):
        return f"{message}\nWarning: {self.warning}" if self.warning else message

    async def verify(self, *, allow_public_probe=False, approvals=False):
        bot, _, _ = self.expected
        if self.gateway.user.id != bot:
            raise BridgeError("Token does not match the specified Discord bot.")
        app = await rest(self.gateway.application_info(), self)
        await self.gateway.ready.wait()
        self.reverify(allow_public_probe=allow_public_probe)
        if app.team is not None or app.owner is None:
            raise BridgeError(
                "A personal bot application is required for owner verification."
            )
        if approvals and app.interactions_endpoint_url:
            raise BridgeError(
                "This bot sends button clicks to an Interactions Endpoint URL. "
                "Omit --approvals or use a separate bot."
            )
        return app.owner.id

    def reverify(self, *, allow_public_probe=False):
        _, guild, channel = self.expected
        target = self.gateway.get_channel(channel)
        if (
            not isinstance(target, discord.TextChannel)
            or target.is_news()
            or target.guild.id != guild
            or target.guild.unavailable
        ):
            raise BridgeError(
                "Expected a visible regular text channel in the selected server."
            )
        self.warning = check_access(
            target, self.gateway.guilds, allow_public_probe=allow_public_probe
        )
        snapshot = {
            who.id: tuple(mask.value for mask in grant.pair())
            for who, grant in target.overwrites.items()
        }
        if self.snapshot is None:
            self.snapshot = snapshot
        elif snapshot != self.snapshot:
            raise BridgeError("Channel permissions changed. Verify the pairing again.")
        self.target = target
        self.sender = target.guild.me.display_name

    async def on_message(self, message):
        if (
            self.failed.is_set()
            or not self.inbox
            or not self.route
            or not message.guild
            or message.author.bot
            or message.webhook_id
        ):
            return
        if self.route.permits(message.guild.id, message.channel.id, message.author.id):
            try:
                self.inbox.put_nowait(message)
            except asyncio.QueueFull:
                self.failed.set()

    async def say(self, text):
        if SECRET.search(text):
            text = "Potential credential in message. View locally."
        # Count UTF-16 units so non-BMP characters don't overshoot Discord's limit.
        while text:
            chunk = text[:2000]
            if len(chunk.encode("utf-16-le")) > 4000:
                chunk = chunk[:1000]
            text = text[len(chunk) :]
            if chunk.strip():
                while not self.gateway.ready.is_set() and not self.failed.is_set():
                    await self.gateway.ready.wait()
                if self.failed.is_set():
                    raise BridgeError("Discord route unavailable. Delivery stopped.")
                await rest(self.target.send(chunk, suppress_embeds=True), self)

    async def card(self, text, decide, deny):
        if self.failed.is_set():
            raise BridgeError("Discord route unavailable. Review the request locally.")
        card = Card(self.route, text, decide, deny, self)
        card.message = await rest(
            self.target.send(text, view=card if decide else None, suppress_embeds=True),
            self,
        )
        return card
