"""Discord components for a single operator decision. No arbitrary RPC input."""

import asyncio
import json
import logging
import time

import discord
from websockets.exceptions import WebSocketException

from .codex import BridgeError
from .filters import sensitive

log = logging.getLogger(__name__)
LIFETIME = 300


def caption(value, limit=80):
    return (
        " ".join(value.split())
        .encode("utf-16-le")[: 2 * limit]
        .decode("utf-16-le", errors="ignore")
        or "Field"
    )


class Answer(discord.ui.Modal):
    def __init__(self, control, field):
        super().__init__(title="Operator input", timeout=LIFETIME)
        self.control = control
        self.generation = control.generation
        self.value = discord.ui.TextInput(
            label=caption(field.label, 45),
            style=discord.TextStyle.paragraph,
            placeholder="Non-secret answers only",
            max_length=4000,
        )
        self.add_item(self.value)

    async def on_submit(self, interaction):
        if await self.control.authorized(interaction, self.generation):
            await self.control.enter(interaction, self.value.value)

    async def on_error(self, interaction, error):
        await self.control.report(interaction)


class Controls(discord.ui.View):
    """Only the paired owner can change pages, enter values or send a decision."""

    def __init__(self, route, text, decide, review, binding):
        super().__init__(timeout=LIFETIME)
        self.binding = binding
        self.route, self.text, self.decide, self.review = route, text, decide, review
        self.expires = time.monotonic() + LIFETIME
        self.sent = self.closed = False
        self.generation = 0
        self.values = {}
        if decide:
            self.menu()

    def available(self, interaction, generation):
        return (
            generation == self.generation
            and not self.closed
            and not self.sent
            and self.decide is not None
            and time.monotonic() < self.expires
            and (not self.binding or self.binding.online)
            and interaction.message
            and interaction.message.id == self.message.id
            and not interaction.user.bot
            and self.route.permits(
                interaction.guild_id, interaction.channel_id, interaction.user.id
            )
        )

    async def authorized(self, interaction, generation):
        if self.available(interaction, generation):
            return True
        await interaction.response.send_message("Not available.", ephemeral=True)
        return False

    async def report(self, interaction):
        # discord.py's default exception logger may include private modal data.
        log.warning(
            "Operator interaction failed. Check the route and pending requests."
        )
        try:
            send = (
                interaction.followup.send
                if interaction.response.is_done()
                else interaction.response.send_message
            )
            await send(
                "Action unconfirmed. Check Codex or use !pending. No automatic retry.",
                ephemeral=True,
            )
        except (discord.HTTPException, OSError):
            pass

    async def on_error(self, interaction, error, item):
        await self.report(interaction)

    async def on_timeout(self):
        await self.close(
            "Controls expired. Send !pending to refresh unresolved requests."
        )

    def reset(self):
        self.generation += 1
        self.clear_items()

    def button(self, label, action, *args, row=0, style=discord.ButtonStyle.secondary):
        button = discord.ui.Button(label=caption(label), style=style, row=row)
        generation = self.generation

        async def press(interaction):
            if await self.authorized(interaction, generation):
                await action(interaction, *args)

        button.callback = press
        self.add_item(button)
        return button

    def menu(self, page=0):
        self.reset()
        self.values.clear()
        choices = self.review.choices
        for choice in choices[page : page + 4]:
            negative = choice.label.startswith(("Decline", "Deny", "Cancel"))
            self.button(
                choice.label,
                self.confirm if choice.confirm else self.choose,
                choice,
                style=discord.ButtonStyle.danger
                if negative
                else discord.ButtonStyle.primary,
            )
        if self.review.form:
            self.button(
                "Answer questions",
                self.question,
                0,
                0,
                row=1,
                style=discord.ButtonStyle.primary,
            )
        if page:
            self.button("Previous decisions", self.page, page - 4, row=1)
        if page + 4 < len(choices):
            self.button("More decisions", self.page, page + 4, row=1)

    async def page(self, interaction, page=0):
        self.menu(page)
        await interaction.response.edit_message(view=self)

    async def confirm(self, interaction, choice):
        self.reset()
        self.button(
            "Confirm " + choice.label,
            self.choose,
            choice,
            style=discord.ButtonStyle.danger,
        )
        self.button("Back", self.page)
        await interaction.response.edit_message(view=self)

    async def question(self, interaction, index, start=0):
        self.reset()
        self.index = index
        fields = self.review.form.fields
        field = fields[index]
        options = field.options
        title = f"{index + 1}/{len(fields)} · {field.label}"
        if options:
            items = [
                discord.SelectOption(
                    label=caption(f"{i + 1}. {option}", 100), value=str(i)
                )
                for i, option in enumerate(options[start : start + 25], start)
            ]
            select = discord.ui.Select(
                placeholder=caption(title, 100), options=items, row=0
            )
            generation = self.generation

            async def selected(event):
                if await self.authorized(event, generation):
                    value = select.values[0]
                    if value not in {item.value for item in items}:
                        await event.response.send_message(
                            "Invalid selection.", ephemeral=True
                        )
                        return
                    await self.enter(event, options[int(value)])

            select.callback = selected
            self.add_item(select)
            if start:
                self.button("Previous options", self.question, index, start - 25, row=1)
            if start + 25 < len(options):
                self.button("More options", self.question, index, start + 25, row=1)
        if field.free:
            self.button("Enter " + title, self.open_field, field, row=1)
        if not field.required:
            self.button("Skip optional field", self.enter, "", row=2)
        self.button("Start over", self.page, row=2)
        await interaction.response.edit_message(view=self)

    async def open_field(self, interaction, field):
        await interaction.response.send_modal(Answer(self, field))

    async def enter(self, interaction, value):
        if sensitive(value):
            await interaction.response.send_message(
                "Possible credential. No answer saved.", ephemeral=True
            )
            return
        fields = self.review.form.fields
        self.values[fields[self.index].key] = value
        if self.index + 1 < len(fields):
            await self.question(interaction, self.index + 1)
            return
        try:
            self.review.form.encode(self.values)
        except ValueError:
            await self.page(interaction)
            await interaction.followup.send(
                "Invalid or sensitive answer. Check the requested formats and start again.",
                ephemeral=True,
            )
            return
        self.reset()
        generation = self.generation
        self.button("Start over", self.page)
        await interaction.response.edit_message(view=self)
        preview = json.dumps(self.values, ensure_ascii=True, indent=2).replace(
            chr(96), r"\u0060"
        )
        for i in range(0, len(preview), 1800):
            if not self.available(interaction, generation):
                return
            await interaction.followup.send(
                "```json\n" + preview[i : i + 1800] + "\n```", ephemeral=True
            )

        if self.available(interaction, generation):
            self.reset()
            self.button(
                "Submit answers",
                self.choose,
                dict(self.values),
                style=discord.ButtonStyle.primary,
            )
            self.button("Start over", self.page)
            await self.message.edit(view=self)

    async def choose(self, interaction, decision):
        generation = self.generation
        if not await self.authorized(interaction, generation):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if self.binding:
                try:
                    async with asyncio.timeout(12):
                        owner = await self.binding.verify(approvals=True)
                    if owner != self.route.user:
                        raise BridgeError("Discord owner changed.")
                except (BridgeError, discord.HTTPException, OSError):
                    self.binding.failure_reason = (
                        "Could not reverify Discord access. Check the pairing."
                    )
                    self.binding.failed.set()
                    raise
            sent = self.available(interaction, generation) and await self.decide(
                self, decision
            )
            note = (
                "Sent to Codex. Wait for resolution." if sent else "No longer pending."
            )
        except (
            BridgeError,
            discord.HTTPException,
            OSError,
            WebSocketException,
            ValueError,
        ):
            note = "Decision unconfirmed. Check Codex. No automatic retry."
        await interaction.followup.send(note, ephemeral=True)
