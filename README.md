# Custom Ticket Bot

A customizable Discord ticket bot inspired by Ticket Tool / Ticket v2.

## Features

- Slash command setup
- Ticket panel with dropdown categories
- Custom panel title, description, and welcome message
- Staff role support
- Ticket claim button
- Close ticket button
- Transcript button
- Automatic transcript on close
- Logs channel
- Separate ticket category/channel category
- Add or remove users from tickets
- Rename tickets
- SQLite database
- Railway friendly

## Setup

### 1. Install packages

```bash
pip install -r requirements.txt
```

### 2. Create `.env`

Copy `.env.example` and rename it to `.env`.

Put your bot token:

```env
DISCORD_TOKEN=your_token_here
```

### 3. Discord Developer Portal

Turn on:

- Server Members Intent

You do not need Message Content Intent for the ticket system.

### 4. Run

```bash
python bot.py
```

## Railway Setup

Add these variables in Railway:

```env
DISCORD_TOKEN=your_token_here
DB_PATH=tickets.db
BOT_PREFIX=!
EMBED_COLOR=5865F2
```

Start command:

```bash
python bot.py
```

## Slash Commands

### Main setup

```text
/ticket_setup staff_role:@Staff log_channel:#logs ticket_category:Tickets transcript_channel:#transcripts max_open:1
```

### Add dropdown categories

```text
/ticket_add_category label:Support description:Get help from staff emoji:🎫
/ticket_add_category label:Partnership description:Apply for partnership emoji:🤝
/ticket_add_category label:Report description:Report a member emoji:⚠️
/ticket_add_category label:Perks description:Claim your perks emoji:💎
```

### Send panel

Use this in the channel where you want the panel:

```text
/ticket_panel
```

### Customize panel

```text
/ticket_customize panel_title:Need Help? panel_description:Select your concern below. welcome_message:Hello {user}! Please explain your concern.
```

`{user}` will mention the ticket creator.

## Ticket Staff Commands

Inside a ticket:

```text
/ticket_add_user user:@member
/ticket_remove_user user:@member
/ticket_rename name:new-ticket-name
/ticket_close reason:Done
```

## Notes

- Bot role must be above staff/member roles it manages.
- Bot needs Manage Channels, Send Messages, View Channels, Attach Files, and Read Message History.
- Dropdowns support up to 25 categories because of Discord limits.
