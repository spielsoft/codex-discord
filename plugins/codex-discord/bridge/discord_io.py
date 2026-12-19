"""Discord gateway and message-bound controls for a single channel."""

import asyncio
import logging
import time

import discord
from websockets.exceptions import WebSocketException

from .codex import BridgeError
from .session import SECRET
from .storage import identify_delay

log = logging.getLogger(__name__)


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
        log.warning(
            "Bot has access outside this route. Other visible channels: %s; "
            "other servers: %d. Review Discord permissions before sharing.",
            ", ".join(extra) or "none",
            len(guilds) - 1,
        )


class Card(discord.ui.View):
    def __init__(self, route, text, decide, deny):
        super().__init__(timeout=300)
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
        try:
            await self.message.edit(
                content=self.text + "\n**" + status + "**", view=None
            )
        except discord.HTTPException:
            log.warning("Could not remove expired buttons. Decisions remain disabled.")

    async def on_timeout(self):
        await self.close("Discord controls expired. Check locally.")

    async def choose(self, interaction, decision):
        allowed = (
            not self.closed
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
    async def approve(self, interaction, button):
        await self.choose(interaction, "accept")

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction, button):
        await self.choose(interaction, self.deny)


class Gateway(discord.Client):
    def __init__(self, bot, guild, channel, *, state=None):
        super().__init__(
            intents=discord.Intents(
                guilds=True, guild_messages=True, message_content=True
            ),
            allowed_mentions=discord.AllowedMentions.none(),
            max_messages=None,
        )
        self.expected = (bot, guild, channel)
        self.state_directory = state
        self.route = None
        self.inbox = None
        self.failed = asyncio.Event()

    async def before_identify_hook(self, shard_id, *, initial=False):
        if self.state_directory is None:
            return await super().before_identify_hook(shard_id, initial=initial)
        if self.user is None or self.user.id != self.expected[0]:
            raise BridgeError("Token does not match the specified Discord bot.")
        while delay := await asyncio.to_thread(
            identify_delay, self.state_directory, self.user.id
        ):
            await asyncio.sleep(delay)

    async def verify(self, *, allow_public_probe=False, approvals=False):
        bot, guild, channel = self.expected
        if self.user.id != bot:
            raise BridgeError("Token does not match the specified Discord bot.")
        app = await self.application_info()
        target = self.get_channel(channel)
        if (
            not isinstance(target, discord.TextChannel)
            or target.is_news()
            or target.guild.id != guild
        ):
            raise BridgeError(
                "Expected a visible regular text channel in the selected server."
            )
        check_access(target, self.guilds, allow_public_probe=allow_public_probe)
        if app.team is not None or app.owner is None:
            raise BridgeError(
                "A personal bot application is required for owner verification."
            )
        if approvals and app.interactions_endpoint_url:
            raise BridgeError(
                "This bot sends button clicks to an Interactions Endpoint URL. "
                "Omit --approvals or use a separate bot."
            )
        self.target = target
        print(
            f"Verified Discord sender {target.guild.me.display_name!r} (bot {bot}) in channel {channel}.",
            flush=True,
        )
        return app.owner.id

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

    async def on_disconnect(self):
        # A missed event could invalidate a pending decision. Never replay old chat.
        self.failed.set()

    async def on_guild_channel_update(self, before, after):
        if after.id == self.expected[2] and before.overwrites != after.overwrites:
            self.failed.set()
        else:
            self.recheck()

    def recheck(self):
        if hasattr(self, "target"):
            try:
                check_access(self.target, self.guilds, allow_public_probe=False)
            except BridgeError:
                self.failed.set()

    async def on_guild_channel_create(self, channel):
        self.recheck()

    async def on_guild_join(self, guild):
        self.recheck()

    async def on_guild_role_update(self, before, after):
        self.recheck()

    async def on_guild_role_delete(self, role):
        self.recheck()

    async def on_member_update(self, before, after):
        if after.id == self.expected[0]:
            self.recheck()

    async def on_guild_channel_delete(self, channel):
        if channel.id == self.expected[2]:
            self.failed.set()

    async def on_guild_remove(self, guild):
        if guild.id == self.expected[1]:
            self.failed.set()

    async def on_error(self, event, *args, **kwargs):
        log.error("Discord event failed: %s", event)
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
                if self.failed.is_set():
                    raise BridgeError("Discord route unavailable. Delivery stopped.")
                await self.target.send(chunk, suppress_embeds=True)

    async def card(self, text, decide, deny):
        if self.failed.is_set():
            raise BridgeError("Discord route unavailable. Review the request locally.")
        card = Card(self.route, text, decide, deny)
        card.message = await self.target.send(
            text, view=card if decide else None, suppress_embeds=True
        )
        return card
