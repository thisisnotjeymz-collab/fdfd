import os
import io
import json
import sqlite3
import datetime
from typing import Optional, Dict, Any, List

import discord
from discord.ext import commands
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
DB_PATH = os.getenv("DB_PATH", "tickets.db")
DEFAULT_PREFIX = os.getenv("BOT_PREFIX", "!")
EMBED_COLOR = int(os.getenv("EMBED_COLOR", "5865F2"), 16)

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.messages = True
intents.message_content = False

bot = commands.Bot(command_prefix=DEFAULT_PREFIX, intents=intents)


# ---------------- DATABASE ----------------

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS guild_config (
            guild_id INTEGER PRIMARY KEY,
            staff_role_id INTEGER,
            log_channel_id INTEGER,
            ticket_category_id INTEGER,
            transcript_channel_id INTEGER,
            panel_title TEXT DEFAULT 'Need Help?',
            panel_description TEXT DEFAULT 'Select a category below to create a ticket.',
            welcome_message TEXT DEFAULT 'Hello {user}! Staff will help you soon.',
            max_open INTEGER DEFAULT 1
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS ticket_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            label TEXT,
            description TEXT,
            emoji TEXT,
            category_channel_id INTEGER,
            staff_role_id INTEGER
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            channel_id INTEGER PRIMARY KEY,
            guild_id INTEGER,
            owner_id INTEGER,
            category_label TEXT,
            status TEXT,
            created_at TEXT,
            claimed_by INTEGER
        )
        """)

def ensure_config(guild_id: int):
    with db() as con:
        con.execute("INSERT OR IGNORE INTO guild_config (guild_id) VALUES (?)", (guild_id,))

def get_config(guild_id: int) -> Dict[str, Any]:
    ensure_config(guild_id)
    with db() as con:
        row = con.execute("SELECT * FROM guild_config WHERE guild_id=?", (guild_id,)).fetchone()
        return dict(row)

def get_ticket_categories(guild_id: int) -> List[Dict[str, Any]]:
    with db() as con:
        rows = con.execute("SELECT * FROM ticket_categories WHERE guild_id=? ORDER BY id ASC", (guild_id,)).fetchall()
        return [dict(r) for r in rows]

def get_ticket(channel_id: int) -> Optional[Dict[str, Any]]:
    with db() as con:
        row = con.execute("SELECT * FROM tickets WHERE channel_id=?", (channel_id,)).fetchone()
        return dict(row) if row else None

def is_staff(member: discord.Member, cfg: Dict[str, Any]) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    role_id = cfg.get("staff_role_id")
    return bool(role_id and any(r.id == int(role_id) for r in member.roles))


# ---------------- UI ----------------

class TicketControls(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.primary, custom_id="ticket_claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = get_config(interaction.guild_id)
        if not is_staff(interaction.user, cfg):
            return await interaction.response.send_message("Only staff can claim tickets.", ephemeral=True)

        ticket = get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)

        with db() as con:
            con.execute("UPDATE tickets SET claimed_by=? WHERE channel_id=?", (interaction.user.id, interaction.channel_id))

        await interaction.response.send_message(f"Ticket claimed by {interaction.user.mention}.")

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="ticket_close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = get_ticket(interaction.channel_id)
        if not ticket:
            return await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)

        cfg = get_config(interaction.guild_id)
        if interaction.user.id != ticket["owner_id"] and not is_staff(interaction.user, cfg):
            return await interaction.response.send_message("Only the ticket owner or staff can close this.", ephemeral=True)

        await interaction.response.send_modal(CloseReasonModal())

    @discord.ui.button(label="Transcript", style=discord.ButtonStyle.secondary, custom_id="ticket_transcript")
    async def transcript(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = get_config(interaction.guild_id)
        if not is_staff(interaction.user, cfg):
            return await interaction.response.send_message("Only staff can create transcript.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        file = await make_transcript(interaction.channel)
        await interaction.followup.send("Transcript created.", file=file, ephemeral=True)


class CloseReasonModal(discord.ui.Modal, title="Close Ticket"):
    reason = discord.ui.TextInput(
        label="Reason",
        placeholder="Put reason here...",
        required=False,
        max_length=300
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await close_ticket(interaction, str(self.reason) or "No reason provided")


class TicketDropdown(discord.ui.Select):
    def __init__(self, categories: List[Dict[str, Any]]):
        options = []
        for c in categories[:25]:
            emoji = c.get("emoji") or None
            options.append(discord.SelectOption(
                label=c["label"][:100],
                description=(c.get("description") or "Create ticket")[:100],
                emoji=emoji
            ))
        super().__init__(
            placeholder="Choose ticket category...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket_dropdown"
        )

    async def callback(self, interaction: discord.Interaction):
        await create_ticket(interaction, self.values[0])


class TicketPanelView(discord.ui.View):
    def __init__(self, categories: List[Dict[str, Any]]):
        super().__init__(timeout=None)
        self.add_item(TicketDropdown(categories))


# ---------------- TICKET FUNCTIONS ----------------

async def create_ticket(interaction: discord.Interaction, category_label: str):
    guild = interaction.guild
    member = interaction.user
    cfg = get_config(guild.id)

    with db() as con:
        open_count = con.execute(
            "SELECT COUNT(*) FROM tickets WHERE guild_id=? AND owner_id=? AND status='open'",
            (guild.id, member.id)
        ).fetchone()[0]

    if open_count >= int(cfg.get("max_open") or 1):
        return await interaction.response.send_message(
            f"You already have {open_count} open ticket(s).",
            ephemeral=True
        )

    categories = get_ticket_categories(guild.id)
    selected = next((c for c in categories if c["label"] == category_label), None)

    parent_id = selected.get("category_channel_id") if selected else cfg.get("ticket_category_id")
    parent = guild.get_channel(int(parent_id)) if parent_id else None

    staff_role_id = selected.get("staff_role_id") if selected and selected.get("staff_role_id") else cfg.get("staff_role_id")
    staff_role = guild.get_role(int(staff_role_id)) if staff_role_id else None

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
    }

    if staff_role:
        overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True, read_message_history=True)

    safe_name = "".join(ch for ch in member.name.lower() if ch.isalnum() or ch in "-_")[:20]
    channel_name = f"ticket-{safe_name}"

    channel = await guild.create_text_channel(
        name=channel_name,
        category=parent if isinstance(parent, discord.CategoryChannel) else None,
        overwrites=overwrites,
        reason=f"Ticket created by {member}"
    )

    now = datetime.datetime.utcnow().isoformat()
    with db() as con:
        con.execute(
            "INSERT INTO tickets (channel_id, guild_id, owner_id, category_label, status, created_at, claimed_by) VALUES (?, ?, ?, ?, 'open', ?, NULL)",
            (channel.id, guild.id, member.id, category_label, now)
        )

    embed = discord.Embed(
        title=f"{category_label} Ticket",
        description=(cfg.get("welcome_message") or "Hello {user}! Staff will help you soon.").replace("{user}", member.mention),
        color=EMBED_COLOR
    )
    embed.add_field(name="User", value=member.mention, inline=True)
    embed.add_field(name="Category", value=category_label, inline=True)
    embed.set_footer(text="Use the buttons below to manage this ticket.")

    await channel.send(content=staff_role.mention if staff_role else None, embed=embed, view=TicketControls())
    await interaction.response.send_message(f"Ticket created: {channel.mention}", ephemeral=True)
    await send_log(guild, f"🎫 Ticket created by {member.mention}: {channel.mention} | Category: **{category_label}**")


async def close_ticket(interaction: discord.Interaction, reason: str):
    channel = interaction.channel
    guild = interaction.guild
    ticket = get_ticket(channel.id)
    cfg = get_config(guild.id)

    file = await make_transcript(channel)

    transcript_channel = guild.get_channel(int(cfg["transcript_channel_id"])) if cfg.get("transcript_channel_id") else None
    log_channel = guild.get_channel(int(cfg["log_channel_id"])) if cfg.get("log_channel_id") else None

    embed = discord.Embed(
        title="Ticket Closed",
        color=discord.Color.red()
    )
    embed.add_field(name="Channel", value=channel.name, inline=False)
    embed.add_field(name="Closed by", value=interaction.user.mention, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)

    if transcript_channel:
        await transcript_channel.send(embed=embed, file=file)
    elif log_channel:
        await log_channel.send(embed=embed, file=file)

    with db() as con:
        con.execute("UPDATE tickets SET status='closed' WHERE channel_id=?", (channel.id,))

    await interaction.followup.send("Ticket closing...", ephemeral=True)
    await send_log(guild, f"🔒 Ticket closed: **{channel.name}** by {interaction.user.mention}. Reason: {reason}")
    await channel.delete(reason=f"Ticket closed: {reason}")


async def make_transcript(channel: discord.TextChannel) -> discord.File:
    lines = []
    async for msg in channel.history(limit=None, oldest_first=True):
        time = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
        author = f"{msg.author} ({msg.author.id})"
        content = msg.content or ""
        attachments = " ".join(a.url for a in msg.attachments)
        if attachments:
            content += f" [Attachments: {attachments}]"
        lines.append(f"[{time}] {author}: {content}")

    text = "\n".join(lines) if lines else "No messages."
    data = io.BytesIO(text.encode("utf-8"))
    return discord.File(data, filename=f"transcript-{channel.name}.txt")


async def send_log(guild: discord.Guild, message: str):
    cfg = get_config(guild.id)
    log_id = cfg.get("log_channel_id")
    if not log_id:
        return
    ch = guild.get_channel(int(log_id))
    if ch:
        await ch.send(message)


# ---------------- SLASH COMMANDS ----------------

@bot.event
async def on_ready():
    init_db()
    bot.add_view(TicketControls())
    print(f"Logged in as {bot.user} ({bot.user.id})")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} command(s).")
    except Exception as e:
        print(f"Sync failed: {e}")


@bot.tree.command(name="ticket_setup", description="Set main ticket settings.")
@app_commands.checks.has_permissions(manage_guild=True)
async def ticket_setup(
    interaction: discord.Interaction,
    staff_role: discord.Role,
    log_channel: discord.TextChannel,
    ticket_category: discord.CategoryChannel,
    transcript_channel: Optional[discord.TextChannel] = None,
    max_open: Optional[int] = 1
):
    ensure_config(interaction.guild_id)
    with db() as con:
        con.execute("""
        UPDATE guild_config
        SET staff_role_id=?, log_channel_id=?, ticket_category_id=?, transcript_channel_id=?, max_open=?
        WHERE guild_id=?
        """, (
            staff_role.id,
            log_channel.id,
            ticket_category.id,
            transcript_channel.id if transcript_channel else None,
            max_open or 1,
            interaction.guild_id
        ))

    await interaction.response.send_message("Ticket settings saved.", ephemeral=True)


@bot.tree.command(name="ticket_add_category", description="Add a ticket dropdown category.")
@app_commands.checks.has_permissions(manage_guild=True)
async def ticket_add_category(
    interaction: discord.Interaction,
    label: str,
    description: str,
    emoji: Optional[str] = None,
    category_channel: Optional[discord.CategoryChannel] = None,
    staff_role: Optional[discord.Role] = None
):
    ensure_config(interaction.guild_id)
    with db() as con:
        con.execute("""
        INSERT INTO ticket_categories (guild_id, label, description, emoji, category_channel_id, staff_role_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (
            interaction.guild_id,
            label,
            description,
            emoji,
            category_channel.id if category_channel else None,
            staff_role.id if staff_role else None
        ))

    await interaction.response.send_message(f"Added category: **{label}**", ephemeral=True)


@bot.tree.command(name="ticket_remove_category", description="Remove a ticket category by label.")
@app_commands.checks.has_permissions(manage_guild=True)
async def ticket_remove_category(interaction: discord.Interaction, label: str):
    with db() as con:
        con.execute("DELETE FROM ticket_categories WHERE guild_id=? AND label=?", (interaction.guild_id, label))
    await interaction.response.send_message(f"Removed category: **{label}**", ephemeral=True)


@bot.tree.command(name="ticket_panel", description="Send ticket panel in this channel.")
@app_commands.checks.has_permissions(manage_guild=True)
async def ticket_panel(interaction: discord.Interaction):
    cfg = get_config(interaction.guild_id)
    categories = get_ticket_categories(interaction.guild_id)

    if not categories:
        return await interaction.response.send_message(
            "Add at least one category first using /ticket_add_category.",
            ephemeral=True
        )

    embed = discord.Embed(
        title=cfg.get("panel_title") or "Need Help?",
        description=cfg.get("panel_description") or "Select a category below to create a ticket.",
        color=EMBED_COLOR
    )
    embed.set_footer(text="Ticket System")

    await interaction.channel.send(embed=embed, view=TicketPanelView(categories))
    await interaction.response.send_message("Ticket panel sent.", ephemeral=True)


@bot.tree.command(name="ticket_customize", description="Customize ticket panel text and welcome message.")
@app_commands.checks.has_permissions(manage_guild=True)
async def ticket_customize(
    interaction: discord.Interaction,
    panel_title: Optional[str] = None,
    panel_description: Optional[str] = None,
    welcome_message: Optional[str] = None
):
    ensure_config(interaction.guild_id)
    cfg = get_config(interaction.guild_id)

    with db() as con:
        con.execute("""
        UPDATE guild_config SET panel_title=?, panel_description=?, welcome_message=? WHERE guild_id=?
        """, (
            panel_title or cfg["panel_title"],
            panel_description or cfg["panel_description"],
            welcome_message or cfg["welcome_message"],
            interaction.guild_id
        ))

    await interaction.response.send_message("Customization saved.", ephemeral=True)


@bot.tree.command(name="ticket_add_user", description="Add a user to this ticket.")
async def ticket_add_user(interaction: discord.Interaction, user: discord.Member):
    ticket = get_ticket(interaction.channel_id)
    cfg = get_config(interaction.guild_id)
    if not ticket:
        return await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
    if not is_staff(interaction.user, cfg):
        return await interaction.response.send_message("Only staff can use this.", ephemeral=True)

    await interaction.channel.set_permissions(user, view_channel=True, send_messages=True, read_message_history=True)
    await interaction.response.send_message(f"Added {user.mention} to the ticket.")


@bot.tree.command(name="ticket_remove_user", description="Remove a user from this ticket.")
async def ticket_remove_user(interaction: discord.Interaction, user: discord.Member):
    ticket = get_ticket(interaction.channel_id)
    cfg = get_config(interaction.guild_id)
    if not ticket:
        return await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
    if not is_staff(interaction.user, cfg):
        return await interaction.response.send_message("Only staff can use this.", ephemeral=True)

    await interaction.channel.set_permissions(user, overwrite=None)
    await interaction.response.send_message(f"Removed {user.mention} from the ticket.")


@bot.tree.command(name="ticket_rename", description="Rename this ticket.")
async def ticket_rename(interaction: discord.Interaction, name: str):
    ticket = get_ticket(interaction.channel_id)
    cfg = get_config(interaction.guild_id)
    if not ticket:
        return await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
    if not is_staff(interaction.user, cfg):
        return await interaction.response.send_message("Only staff can use this.", ephemeral=True)

    safe = name.lower().replace(" ", "-")[:80]
    await interaction.channel.edit(name=safe)
    await interaction.response.send_message(f"Renamed ticket to **{safe}**.")


@bot.tree.command(name="ticket_close", description="Close this ticket.")
async def ticket_close_cmd(interaction: discord.Interaction, reason: Optional[str] = "No reason provided"):
    ticket = get_ticket(interaction.channel_id)
    cfg = get_config(interaction.guild_id)

    if not ticket:
        return await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
    if interaction.user.id != ticket["owner_id"] and not is_staff(interaction.user, cfg):
        return await interaction.response.send_message("Only the ticket owner or staff can close this.", ephemeral=True)

    await interaction.response.defer(ephemeral=True)
    await close_ticket(interaction, reason or "No reason provided")


@bot.tree.command(name="ticket_config", description="Show current ticket config.")
@app_commands.checks.has_permissions(manage_guild=True)
async def ticket_config(interaction: discord.Interaction):
    cfg = get_config(interaction.guild_id)
    cats = get_ticket_categories(interaction.guild_id)

    embed = discord.Embed(title="Ticket Config", color=EMBED_COLOR)
    embed.add_field(name="Staff Role", value=f"<@&{cfg['staff_role_id']}>" if cfg.get("staff_role_id") else "Not set", inline=False)
    embed.add_field(name="Log Channel", value=f"<#{cfg['log_channel_id']}>" if cfg.get("log_channel_id") else "Not set", inline=False)
    embed.add_field(name="Ticket Category", value=f"<#{cfg['ticket_category_id']}>" if cfg.get("ticket_category_id") else "Not set", inline=False)
    embed.add_field(name="Transcript Channel", value=f"<#{cfg['transcript_channel_id']}>" if cfg.get("transcript_channel_id") else "Not set", inline=False)
    embed.add_field(name="Max Open", value=str(cfg.get("max_open") or 1), inline=False)

    if cats:
        embed.add_field(
            name="Dropdown Categories",
            value="\n".join([f"{c.get('emoji') or ''} **{c['label']}** - {c.get('description') or ''}" for c in cats])[:1000],
            inline=False
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)


@ticket_setup.error
@ticket_add_category.error
@ticket_remove_category.error
@ticket_panel.error
@ticket_customize.error
@ticket_config.error
async def admin_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message("You need Manage Server permission.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Error: {error}", ephemeral=True)


if not TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN in .env or Railway Variables.")

bot.run(TOKEN)
