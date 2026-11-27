import os
import discord
from flask import Flask
from threading import Thread
from discord.ext import commands
from datetime import timedelta

app = Flask(__name__)

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def catch_all(path):
    return 'Ok', 200

def run_flask():
    app.run(host='0.0.0.0', port=int(os.getenv('PORT', 8080)), use_reloader=False)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix='!', intents=intents)

PREFIXES = ['SBAN', 'SKICK', 'SMUTE', 'CBAN', 'CKICK', 'CMUTE', 'SD', 'CD']

RULES = {}

for key, value in os.environ.items():
    for prefix in PREFIXES:
        if key.startswith(prefix) and len(key) > len(prefix):
            guild_id = key[len(prefix):]
            if not guild_id.isdigit():
                continue
            patterns = [p.strip() for p in value.split(',') if p.strip()]
            if patterns:
                RULES.setdefault((prefix, guild_id), []).extend(patterns)

def get_action(prefix):
    if prefix.endswith('BAN'):
        return 'ban'
    if prefix.endswith('KICK'):
        return 'kick'
    if prefix.endswith('MUTE'):
        return 'mute'
    if prefix in ('SD', 'CD'):
        return 'delete'
    return None

def get_match_mode(prefix):
    return 'start' if prefix.startswith('S') else 'contain'

def has_perm(interaction, action):
    perms = interaction.user.guild_permissions
    if perms.administrator:
        return True
    if action == 'ban':
        return perms.ban_members
    if action == 'kick':
        return perms.kick_members
    if action == 'mute':
        return perms.moderate_members
    if action == 'delete':
        return perms.manage_messages
    return False

async def apply_action(message, action):
    member = message.author
    if member.bot:
        return
    try:
        if action == 'ban':
            await member.ban(reason='Automatic filter')
        elif action == 'kick':
            await member.kick(reason='Automatic filter')
        elif action == 'mute':
            await member.timeout(timedelta(hours=1), reason='Automatic filter')
    except (discord.Forbidden, discord.HTTPException):
        pass

    try:
        await message.delete()
    except discord.HTTPException:
        pass

def match_content(content, pattern, mode):
    content_lower = content.lower()
    pattern_lower = pattern.lower()
    if mode == 'start':
        return content_lower.startswith(pattern_lower)
    return pattern_lower in content_lower

def evaluate(content, guild_id):
    gid = str(guild_id)
    for prefix in PREFIXES:
        patterns = RULES.get((prefix, gid))
        if not patterns:
            continue
        mode = get_match_mode(prefix)
        for pattern in patterns:
            if match_content(content, pattern, mode):
                return get_action(prefix)
    return None

@bot.event
async def on_message(message):
    if message.author.bot or message.guild is None:
        await bot.process_commands(message)
        return

    action = evaluate(message.content, message.guild.id)
    if action:
        await apply_action(message, action)
        return

    await bot.process_commands(message)

@bot.event
async def on_interaction(interaction):
    if interaction.type != discord.InteractionType.application_command:
        return
    if interaction.guild is None or interaction.user.bot:
        return

    command_name = interaction.command.name if interaction.command else ''
    action = evaluate(command_name, interaction.guild.id)
    if not action:
        return

    member = interaction.user
    try:
        if action == 'ban':
            await member.ban(reason='Automatic filter')
        elif action == 'kick':
            await member.kick(reason='Automatic filter')
        elif action == 'mute':
            await member.timeout(timedelta(hours=1), reason='Automatic filter')
    except (discord.Forbidden, discord.HTTPException):
        pass

    if action == 'delete':
        try:
            if interaction.message:
                await interaction.message.delete()
        except discord.HTTPException:
            pass

@bot.tree.command(name='rules', description='Show the active filters for this server')
async def rules(interaction: discord.Interaction):
    gid = str(interaction.guild_id)
    lines = []

    for prefix in PREFIXES:
        patterns = RULES.get((prefix, gid))
        if not patterns:
            continue
        action = get_action(prefix)
        mode = get_match_mode(prefix)
        mode_label = 'starts with' if mode == 'start' else 'contains'
        patterns_label = ', '.join(f'`{p}`' for p in patterns)
        lines.append(f'**{prefix}** ({action}, {mode_label}): {patterns_label}')

    if not lines:
        await interaction.response.send_message('This server not have blacklist words', ephemeral=True)
        return

    await interaction.response.send_message('\n'.join(lines), ephemeral=True)

@bot.tree.command(name='addrule', description='Add a filter pattern at runtime')
@discord.app_commands.describe(
    prefix='Rule prefix',
    pattern='Word or phrase to filter'
)
@discord.app_commands.choices(prefix=[
    discord.app_commands.Choice(name=p, value=p) for p in PREFIXES
])
async def addrule(interaction: discord.Interaction, prefix: discord.app_commands.Choice[str], pattern: str):
    prefix_value = prefix.value
    action = get_action(prefix_value)
    if not has_perm(interaction, action):
        await interaction.response.send_message('You do not have permission to configure this rule.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (prefix_value, gid)
    if key not in RULES:
        RULES[key] = []
    if pattern in RULES[key]:
        await interaction.response.send_message(f'Pattern `{pattern}` already exists for {prefix_value}.', ephemeral=True)
        return

    RULES[key].append(pattern)
    await interaction.response.send_message(f'Added `{pattern}` to {prefix_value}.', ephemeral=True)

@bot.tree.command(name='removerule', description='Remove a filter pattern at runtime')
@discord.app_commands.describe(
    prefix='Rule prefix',
    pattern='Word or phrase to remove'
)
@discord.app_commands.choices(prefix=[
    discord.app_commands.Choice(name=p, value=p) for p in PREFIXES
])
async def removerule(interaction: discord.Interaction, prefix: discord.app_commands.Choice[str], pattern: str):
    prefix_value = prefix.value
    action = get_action(prefix_value)
    if not has_perm(interaction, action):
        await interaction.response.send_message('You do not have permission to configure this rule.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (prefix_value, gid)
    if key not in RULES or pattern not in RULES[key]:
        await interaction.response.send_message(f'Pattern `{pattern}` not found for {prefix_value}.', ephemeral=True)
        return

    RULES[key].remove(pattern)
    if not RULES[key]:
        del RULES[key]
    await interaction.response.send_message(f'Removed `{pattern}` from {prefix_value}.', ephemeral=True)

@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f'Bot connected as {bot.user}')

def start_bot():
    bot.run(os.getenv('DISCORD_TOKEN'))

if __name__ == '__main__':
    t = Thread(target=run_flask)
    t.daemon = True
    t.start()
    start_bot()
