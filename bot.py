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
EXCEPTIONS = {}
CHANNEL_ACTIONS = {}
CHANNEL_EXCEPTIONS = {}

for key, value in os.environ.items():
    for prefix in PREFIXES:
        if key.startswith(prefix) and len(key) > len(prefix):
            rest = key[len(prefix):]
            if rest.startswith('E'):
                guild_id = rest[1:]
                if not guild_id.isdigit():
                    continue
                patterns = [p.strip() for p in value.split(',') if p.strip()]
                if patterns:
                    EXCEPTIONS.setdefault((prefix, guild_id), []).extend(patterns)
            else:
                guild_id = rest
                if not guild_id.isdigit():
                    continue
                patterns = [p.strip() for p in value.split(',') if p.strip()]
                if patterns:
                    RULES.setdefault((prefix, guild_id), []).extend(patterns)

    for prefix, action in (('KICKALL', 'kick'), ('BANALL', 'ban')):
        if key.startswith(prefix) and len(key) > len(prefix):
            rest = key[len(prefix):]
            if rest.startswith('E'):
                guild_id = rest[1:]
                if not guild_id.isdigit():
                    continue
                ids = [x.strip() for x in value.split(',') if x.strip().isdigit()]
                for entry in ids:
                    CHANNEL_EXCEPTIONS.setdefault((prefix, guild_id), set()).add(int(entry))
            else:
                guild_id = rest
                if not guild_id.isdigit():
                    continue
                channels = [c.strip() for c in value.split(',') if c.strip().isdigit()]
                for channel_id in channels:
                    CHANNEL_ACTIONS[(int(channel_id), guild_id)] = action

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

def is_exception(prefix, guild_id, content):
    gid = str(guild_id)
    patterns = EXCEPTIONS.get((prefix, gid))
    if not patterns:
        return False
    content_lower = content.lower()
    mode = get_match_mode(prefix)
    for pattern in patterns:
        pattern_lower = pattern.lower()
        if mode == 'start':
            if content_lower.startswith(pattern_lower):
                return True
        else:
            if pattern_lower in content_lower:
                return True
    return False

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

async def purge_and_action(member, action, guild, trigger_message):
    try:
        if action == 'ban':
            await member.ban(reason='Channel filter')
        elif action == 'kick':
            await member.kick(reason='Channel filter')
    except (discord.Forbidden, discord.HTTPException):
        pass

    for channel in guild.text_channels:
        try:
            async for msg in channel.history(limit=100):
                if msg.author.id == member.id:
                    await msg.delete()
                elif msg.id == trigger_message.id:
                    continue
                else:
                    break
        except (discord.Forbidden, discord.HTTPException):
            continue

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
                if is_exception(prefix, guild_id, content):
                    continue
                return get_action(prefix)
    return None

@bot.event
async def on_message(message):
    if message.guild is None:
        await bot.process_commands(message)
        return

    channel_key = (message.channel.id, str(message.guild.id))
    if channel_key in CHANNEL_ACTIONS:
        action = CHANNEL_ACTIONS[channel_key]
        if message.author.bot:
            return
        if message.author.id == message.guild.owner_id:
            return

        guild_id = str(message.guild.id)
        excluded = set()
        for prefix in ('KICKALL', 'BANALL'):
            excluded |= CHANNEL_EXCEPTIONS.get((prefix, guild_id), set())
        if message.author.id in excluded:
            return
        if any(role.id in excluded for role in message.author.roles):
            return

        await purge_and_action(message.author, action, message.guild, message)
        return

    if message.author.bot:
        await bot.process_commands(message)
        return

    action = evaluate(message.content, message.guild.id)
    if action:
        await apply_action(message, action)
        return

    await bot.process_commands(message)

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
        ex_patterns = EXCEPTIONS.get((prefix, gid))
        ex_label = ''
        if ex_patterns:
            ex_label = ' | except: ' + ', '.join(f'`{p}`' for p in ex_patterns)
        lines.append(f'**{prefix}** ({action}, {mode_label}): {patterns_label}{ex_label}')

    for prefix, action in (('KICKALL', 'kick'), ('BANALL', 'ban')):
        channels = [str(cid) for (cid, ggid) in CHANNEL_ACTIONS if ggid == gid]
        if channels:
            ex_ids = CHANNEL_EXCEPTIONS.get((prefix, gid), set())
            ex_label = ''
            if ex_ids:
                ex_label = ' | except: ' + ', '.join(f'`{i}`' for i in ex_ids)
            lines.append(f'**{prefix}** ({action}, any message): {", ".join(f"`{c}`" for c in channels)}{ex_label}')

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

@bot.tree.command(name='addexception', description='Add an exception pattern at runtime')
@discord.app_commands.describe(
    prefix='Rule prefix',
    pattern='Word or phrase to exclude from this rule'
)
@discord.app_commands.choices(prefix=[
    discord.app_commands.Choice(name=p, value=p) for p in PREFIXES
])
async def addexception(interaction: discord.Interaction, prefix: discord.app_commands.Choice[str], pattern: str):
    prefix_value = prefix.value
    action = get_action(prefix_value)
    if not has_perm(interaction, action):
        await interaction.response.send_message('You do not have permission to configure this rule.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (prefix_value, gid)
    if key not in EXCEPTIONS:
        EXCEPTIONS[key] = []
    if pattern in EXCEPTIONS[key]:
        await interaction.response.send_message(f'Exception `{pattern}` already exists for {prefix_value}.', ephemeral=True)
        return

    EXCEPTIONS[key].append(pattern)
    await interaction.response.send_message(f'Added exception `{pattern}` to {prefix_value}.', ephemeral=True)

@bot.tree.command(name='removeexception', description='Remove an exception pattern at runtime')
@discord.app_commands.describe(
    prefix='Rule prefix',
    pattern='Word or phrase to remove from exceptions'
)
@discord.app_commands.choices(prefix=[
    discord.app_commands.Choice(name=p, value=p) for p in PREFIXES
])
async def removeexception(interaction: discord.Interaction, prefix: discord.app_commands.Choice[str], pattern: str):
    prefix_value = prefix.value
    action = get_action(prefix_value)
    if not has_perm(interaction, action):
        await interaction.response.send_message('You do not have permission to configure this rule.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (prefix_value, gid)
    if key not in EXCEPTIONS or pattern not in EXCEPTIONS[key]:
        await interaction.response.send_message(f'Exception `{pattern}` not found for {prefix_value}.', ephemeral=True)
        return

    EXCEPTIONS[key].remove(pattern)
    if not EXCEPTIONS[key]:
        del EXCEPTIONS[key]
    await interaction.response.send_message(f'Removed exception `{pattern}` from {prefix_value}.', ephemeral=True)

@bot.tree.command(name='addchannel', description='Add a channel to KICKALL/BANALL')
@discord.app_commands.describe(
    action='Kick or ban on any message in the channel',
    channel='Target channel'
)
@discord.app_commands.choices(action=[
    discord.app_commands.Choice(name='kick', value='kick'),
    discord.app_commands.Choice(name='ban', value='ban'),
])
async def addchannel(interaction: discord.Interaction, action: discord.app_commands.Choice[str], channel: discord.TextChannel):
    needed = 'kick_members' if action.value == 'kick' else 'ban_members'
    if not (interaction.user.guild_permissions.administrator or getattr(interaction.user.guild_permissions, needed)):
        await interaction.response.send_message('You do not have permission to configure this.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    CHANNEL_ACTIONS[(channel.id, gid)] = action.value
    await interaction.response.send_message(f'Channel {channel.mention} set to `{action.value}` on any message.', ephemeral=True)

@bot.tree.command(name='removechannel', description='Remove a channel from KICKALL/BANALL')
@discord.app_commands.describe(channel='Target channel')
async def removechannel(interaction: discord.Interaction, channel: discord.TextChannel):
    if not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.ban_members or interaction.user.guild_permissions.kick_members):
        await interaction.response.send_message('You do not have permission to configure this.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (channel.id, gid)
    if key not in CHANNEL_ACTIONS:
        await interaction.response.send_message(f'Channel {channel.mention} is not configured.', ephemeral=True)
        return

    del CHANNEL_ACTIONS[key]
    await interaction.response.send_message(f'Channel {channel.mention} removed.', ephemeral=True)

@bot.tree.command(name='addchannelexception', description='Add a user or role exempt from KICKALL/BANALL')
@discord.app_commands.describe(
    prefix='KICKALL or BANALL',
    target='User or role to exempt'
)
@discord.app_commands.choices(prefix=[
    discord.app_commands.Choice(name='KICKALL', value='KICKALL'),
    discord.app_commands.Choice(name='BANALL', value='BANALL'),
])
async def addchannelexception(interaction: discord.Interaction, prefix: discord.app_commands.Choice[str], target: str):
    needed = 'kick_members' if prefix.value == 'KICKALL' else 'ban_members'
    if not (interaction.user.guild_permissions.administrator or getattr(interaction.user.guild_permissions, needed)):
        await interaction.response.send_message('You do not have permission to configure this.', ephemeral=True)
        return

    target_id = target.strip()
    if not target_id.isdigit():
        await interaction.response.send_message('Target must be a numeric user or role ID.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (prefix.value, gid)
    CHANNEL_EXCEPTIONS.setdefault(key, set()).add(int(target_id))
    await interaction.response.send_message(f'Added `{target_id}` as exception for {prefix.value}.', ephemeral=True)

@bot.tree.command(name='removechannelexception', description='Remove a user or role exemption from KICKALL/BANALL')
@discord.app_commands.describe(
    prefix='KICKALL or BANALL',
    target='User or role ID to remove'
)
@discord.app_commands.choices(prefix=[
    discord.app_commands.Choice(name='KICKALL', value='KICKALL'),
    discord.app_commands.Choice(name='BANALL', value='BANALL'),
])
async def removechannelexception(interaction: discord.Interaction, prefix: discord.app_commands.Choice[str], target: str):
    needed = 'kick_members' if prefix.value == 'KICKALL' else 'ban_members'
    if not (interaction.user.guild_permissions.administrator or getattr(interaction.user.guild_permissions, needed)):
        await interaction.response.send_message('You do not have permission to configure this.', ephemeral=True)
        return

    target_id = target.strip()
    if not target_id.isdigit():
        await interaction.response.send_message('Target must be a numeric user or role ID.', ephemeral=True)
        return

    gid = str(interaction.guild_id)
    key = (prefix.value, gid)
    ids = CHANNEL_EXCEPTIONS.get(key, set())
    if int(target_id) not in ids:
        await interaction.response.send_message(f'`{target_id}` is not an exception for {prefix.value}.', ephemeral=True)
        return

    ids.discard(int(target_id))
    if not ids:
        del CHANNEL_EXCEPTIONS[key]
    await interaction.response.send_message(f'Removed `{target_id}` from {prefix.value} exceptions.', ephemeral=True)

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
