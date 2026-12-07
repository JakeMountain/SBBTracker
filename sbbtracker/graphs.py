import json
from collections import defaultdict

import numpy as np
import pandas as pd

from sbbtracker.languages import tr

# matplotlib is imported inside the functions that draw: this module is imported at start-up (for LivePlayerStates
# and the graph names), and matplotlib is loaded after the window is up (sbbtracker.plotting).

matches_per_hero = tr("Matches per Hero")
mmr_change = tr("MMR Graph")
placement_distribution = tr("Placement Distribution")
rolling_placement = tr("Average Placement Trend")
graph_types = [matches_per_hero, mmr_change, placement_distribution, rolling_placement]
ranged_graphs = {mmr_change, rolling_placement}  # graphs that use the "# Matches" range
color_palettes = {
    'paired':  ['#a6cee3', '#1f78b4', '#b2df8a', '#33a02c', '#fb9a99', '#e31a1c', '#fdbf6f', '#ff7f00'],
    'set':     ['#e41a1c', '#377eb8', '#4daf4a', '#984ea3', '#ff7f00', '#ffff33', '#a65628', '#f781bf'],
    'vibrant': ['#0077BB', '#33BBEE', '#009988', '#EE7733', '#CC3311', '#EE3377', '#BBBBBB', '#000000'],
    'scarbo':  ['#000000', '#990000', '#0000CC', '#FF0000', '#4747eb', '#e08585', '#bdbddb', '#FFFFFF'],
}


class LivePlayerStates:
    def __init__(self):
        self.ids_to_health = defaultdict(dict)
        self.ids_to_xp = defaultdict(dict)
        self.ids_to_fractional_xp = defaultdict(dict)
        self.ids_to_heroes = defaultdict(list)
        self.ids_to_hero_ids = defaultdict(list)

    def update_player(self, playerid, round_number, health, xp, hero, hero_id):
        self.ids_to_health[playerid][round_number] = health
        self.ids_to_xp[playerid][round_number] = xp
        self.ids_to_fractional_xp[playerid][round_number] = float(f"{xp[0]}.{int(xp[2]) * 333333333}")
        self.ids_to_heroes[playerid].append(hero)
        self.ids_to_hero_ids[playerid].append(hero_id)

    def get_ids(self):
        return list(self.ids_to_heroes.keys())

    def get_hero(self, player_id):
        return self.ids_to_heroes[player_id][-1]

    def get_healths(self, player_id):
        return self.ids_to_health[player_id]

    def get_xps(self, player_id):
        return self.ids_to_xp[player_id]

    def get_fractional_xps(self, player_id):
        return self.ids_to_fractional_xp[player_id]

    def clear(self):
        self.ids_to_health.clear()
        self.ids_to_xp.clear()
        self.ids_to_fractional_xp.clear()
        self.ids_to_heroes.clear()
        self.ids_to_hero_ids.clear()

    def json_friendly(self):
        players = [
            {
                "player-id": player_id,
                "heroes": self.ids_to_hero_ids[player_id],
                "healths": self.ids_to_health[player_id],
                "xps": self.ids_to_xp[player_id]
            } for player_id in self.ids_to_heroes.keys()
        ]
        return players

    def to_json(self):
        return json.dumps(self.json_friendly(), separators=(',', ':'))

# live graphs


def palette_colors(palette):
    return color_palettes.get(palette) or color_palettes['paired']


def live_health_graph(states: LivePlayerStates, ax, palette):
    from matplotlib.ticker import MaxNLocator
    # the log thread may be resetting these states for a new game while we draw: skip players with no data yet
    players = [player for player in states.get_ids() if states.get_healths(player)]
    last_values = [list(states.get_healths(player).values())[-1] for player in players]
    colors = palette_colors(palette)

    idx = np.argsort(np.array(last_values))[::-1]
    players = np.array(players)[idx]

    for index, player in enumerate(players):
        healths = states.get_healths(player)
        x = list(healths.keys())
        y = list(healths.values())

        last_health = y[-1]
        opacity = 1 if last_health > 0 else .2
        # (a lobby with more players than the palette has colors goes around again, rather than not drawing at all)
        ax.plot(x, y, label=states.get_hero(player), alpha=opacity, color=colors[index % len(colors)], linewidth=3.0)
        ax.annotate(y[-1], (x[-1], y[-1]))
    ax.legend(framealpha=1, labelcolor=colors)
    ax.set_xlabel("Turn")
    ax.set_ylabel("Health")
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))

    return ax.figure


def xp_graph(states: LivePlayerStates, ax, palette):
    from matplotlib.ticker import MaxNLocator
    players = [player for player in states.get_ids() if states.get_fractional_xps(player)]
    last_values = [list(states.get_fractional_xps(player).values())[-1] for player in players]
    colors = palette_colors(palette)

    idx = np.argsort(np.array(last_values))[::-1]
    players = np.array(players)[idx]

    for index, player in enumerate(players):
        xps = states.get_fractional_xps(player)
        display_xps = list(states.get_xps(player).values())
        x = list(xps.keys())[0:13]  # filtering only the fist 13 rounds because nothing beyond 6.0 matters
        y = list(xps.values())[0:13]

        ax.plot(x, y, label=states.get_hero(player), color=colors[index % len(colors)], linewidth=3.0)
        ax.annotate(float(display_xps[-1]), (x[-1], y[-1]))
    ax.legend(framealpha=1, labelcolor=colors)
    ax.set_xlabel("Turn")
    ax.set_ylabel("XP")
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    return ax.figure

# static graphs


def hero_freq_graph(df: pd.DataFrame, ax):
    if len(df.index) > 0:
        sorted_df = df.sort_values(by='StartingHero', ascending=True)
        sorted_df = sorted_df[~sorted_df['StartingHero'].str.isspace()]
        heroes = sorted_df["StartingHero"].unique()
        matches = sorted_df.groupby("StartingHero").count()["Placement"].values
        sort_by_wins = matches.argsort()[::-1]
        heroes = heroes[sort_by_wins]
        if len(matches) > 0:
            # catches old data
            ax.barh(heroes, matches[sort_by_wins], .8, color='tab:red')
            ind = range(max(matches) + 1)
            ax.invert_yaxis()
            ax.grid(axis='y')
            # ax.set_xticks(ind)
            ax.set_title("Matches per Hero")

    return ax.figure


def mmr_graph(df: pd.DataFrame, ax, mmr_range):
    mmrs = pd.to_numeric(df["+/-MMR"].tail(mmr_range), errors='coerce').fillna(0).values.astype(int)
    data = np.cumsum(mmrs)
    timeseries = range(1, len(data) + 1)
    ax.axhline(y=0, color='w', linewidth=2.0)  # on this graph's axes (plt.axhline drew on a hidden figure)
    ax.plot(timeseries, data, linewidth=3.0)
    ax.set_ylabel(tr("Cumulative MMR"))
    ax.set_xlabel(tr("Games"))
    ax.set_title(tr("Cumulative MMR over last {0} games").format(mmr_range))
    # ax.set_xticks(range(1, 21))

    return ax.figure


def placement_distribution_graph(df: pd.DataFrame, ax):
    from matplotlib.ticker import MaxNLocator
    placements = pd.to_numeric(df["Placement"], errors='coerce').dropna().astype(int)
    counts = [int((placements == place).sum()) for place in range(1, 9)]
    colors = ['#9FD4A3' if place <= 4 else '#e3365c' for place in range(1, 9)]
    ax.bar(range(1, 9), counts, color=colors)
    ax.set_xticks(range(1, 9))
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_xlabel(tr("Placement"))
    ax.set_ylabel(tr("Games"))
    if len(placements):
        top4 = (placements <= 4).mean() * 100
        ax.set_title(tr("{0} games: average {1:.2f}, top 4 {2:.0f}%, wins {3}").format(
            len(placements), placements.mean(), top4, counts[0]))
    else:
        ax.set_title(tr("No games yet"))
    return ax.figure


def rolling_placement_graph(df: pd.DataFrame, ax, window=25):
    """Average placement over the last `window` games, after each game: like HDT's trend lines, it shows
    whether you're improving without one bad game dominating."""
    from matplotlib.ticker import MaxNLocator
    placements = pd.to_numeric(df["Placement"], errors='coerce').dropna().astype(int).reset_index(drop=True)
    if len(placements) == 0:
        ax.set_title(tr("No games yet"))
        return ax.figure
    rolling = placements.rolling(window, min_periods=1).mean()
    games = range(1, len(placements) + 1)
    ax.scatter(games, placements, s=30, color='#dddddd', alpha=.8, label=tr("Placement"))
    ax.plot(games, rolling, linewidth=3.0, label=tr("Average of last {0}").format(window))
    ax.axhline(y=4.5, color='w', linewidth=1.0, linestyle='--')
    ax.set_ylim(8.5, 0.5)  # 1st place at the top
    ax.set_yticks(range(1, 9))
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_xlabel(tr("Games"))
    ax.set_ylabel(tr("Placement"))
    ax.legend(framealpha=1)
    return ax.figure


def stats_graph(df: pd.DataFrame, graph_type: str, ax, mmr_range=25):
    if graph_type == mmr_change:
        return mmr_graph(df, ax, mmr_range)
    elif graph_type == matches_per_hero:
        return hero_freq_graph(df, ax)
    elif graph_type == placement_distribution:
        return placement_distribution_graph(df, ax)
    elif graph_type == rolling_placement:
        return rolling_placement_graph(df, ax, mmr_range)
