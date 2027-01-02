import copy
import json
import logging
import sys
import os
import re
from collections import namedtuple
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import pandas as pd

if getattr(sys, 'frozen', False):
    # If the application is run as a bundle, the PyInstaller bootloader
    # extends the sys module by a flag frozen=True and sets the app
    # path into variable _MEIPASS'.
    application_path = Path(sys._MEIPASS)
else:
    application_path = Path(__file__).parent.parent

def get_asset(asset_name: str):
    return str(application_path.joinpath(f"../assets/{asset_name}"))

content_id_lookup = {}
hero_list = []
skin_mapping = { # mapping of the skin names to hero, manually collected...
    "RagnaROCK": "Apocalypse",
    "SeveredSoul": "FallenAngel",
    "DragonSculptor": "Geppetto",
    "DragonMotherGwen": "Gwen",
    "SpectralDragon": "HoardDragon",
    "MorganOfTheRose": "MorganleFay",
    "SuperPan": "PeterPants",
    "TrashPanda": "PotionMaster",
    "CircusPup": "PuptheMagicDragon",
    "Dr.Acula": "SadDracula",
    "FestiveDracula": "SadDracula",
    "ThreeLittleWitches": "TheFates",
    "ThreeOldWitches": "TheFates",
    "FrozenPhoenix": "WonderWaddle"
}
# headers:
# UUID|Id|InPool|Name|Cost|Level|Attack|Health|Game Text|Golden or regular|Type|Subtypes|Keywords
# Keyed by Name without spaces: that's how the game's log names cards (docs/data-sources.md).
with open(get_asset("CardFile.txt"), "r") as card_file:
    cardfile_df = pd.read_csv(card_file, delimiter='|')
    for index, row in cardfile_df.iterrows():
        if "Hero" == row["Type"]:
            hero_list.append({ "Id": row["Id"], "Name": row["Name"], "InPool": row["InPool"] })
        name = row["Name"].replace(' ', '')
        if name in content_id_lookup:
            continue
        subtypes = row["Subtypes"].split(" - ") if isinstance(row["Subtypes"], str) else []
        content_id_lookup[name] = { "Id": row["Id"].replace("GOLDEN_", ""), "Name": row["Name"], "InPool": row["InPool"],
                                    "Subtypes": subtypes}


def get_card_data(card_name: str):
    """
    Map the card name (without spaces) to the cards info dict
    Will attempt to shift a hero skin to the default name
    @param card_name: card name (without spaces)
    @return: a dict of the card data
    """
    real_index = skin_mapping.get(card_name, card_name)
    return content_id_lookup[real_index]


_unknown_cards = set()


def _warn_unknown(card_name):
    # The revived game adds and renames cards. An unknown name must never raise: these lookups run on the log and
    # simulator threads, and an exception there silently ended tracking (or simulating) for the rest of the session.
    if card_name not in _unknown_cards:
        _unknown_cards.add(card_name)
        logging.warning(f"Unknown card: {card_name!r}")


def get_card_content_id(card_name: str):
    """
    Map the card name from the log file to the content id (e.g. SBB_HERO_GWEN)
    :param card_name: name of the card (without spaces), e.g. WonderWaddle
    :return: the base card art id, or "" for a card the card file doesn't know
    """
    try:
        return get_card_data(card_name)["Id"]
    except (KeyError, TypeError):
        _warn_unknown(card_name)
        return ""


def get_card_name(card_name: str):
    """Display name of a card; an unknown card keeps the name the log gave it."""
    try:
        return get_card_data(card_name)["Name"]
    except (KeyError, TypeError):
        _warn_unknown(card_name)
        return card_name or ""


@lru_cache(maxsize=1)
def _names_by_id() -> dict:
    names = {}
    for data in content_id_lookup.values():
        names.setdefault(data['Id'], data['Name'])
    return names


def name_of_id(content_id: str) -> str:
    """Display name of a card given by its SBB_ id (as the simulator's input has it); an unknown id stays as it is."""
    return _names_by_id().get(content_id, content_id)


def get_num_heroes():
    return len([v for v in hero_list if v["InPool"]])

@lru_cache(maxsize=1024)  # called for every card on every repaint; the card files don't change while running
def get_card_path(content_id: str):
    """
    Gets the path for the card asset
    :param content_id: the content id of the card, e.g. SBB_HERO_GWEN
    :return: the path card art if it exists, otherwise path to the blank resource
    """
    cards_path = application_path.joinpath("../cards/")
    input_content_id = get_card_content_id(content_id)
    asset_name = input_content_id
    path = cards_path.joinpath(asset_name + ".png")
    if not path.exists() or asset_name == "empty":
        path = Path("../../assets/").joinpath("Empty.png")
    return str(path)


def replace_template_ids(state):
    copied = copy.deepcopy(state)

    def replace(cards):
        for character in cards:
            templateid = character.content_id
            character.content_id = get_card_content_id(templateid)
            if character.subtypes is None:
                character.subtypes = get_subtypes(templateid)
            replace(getattr(character, 'swallowed', None) or ())  # (what a Captain Croc holds)
            replace(getattr(character, 'spells_this_round', None) or ())  # (a hero's)

    for playerid in copied:
        replace(copied[playerid])
    return copied


def get_subtypes(template_id):
    try:
        return content_id_lookup.get(template_id)["Subtypes"]
    except TypeError:
        _warn_unknown(template_id)
        return ""


class BrawlBonus(NamedTuple):
    """The stats a spell gives "this brawl": gone once the brawl is over, or, for some, kept if you won it."""
    attack: int
    health: int
    kept_if_won: bool = False
    to_all: bool = False  # "Give your characters", not "Give a character"


@lru_cache(maxsize=1)
def this_brawl_spells() -> dict:
    """{name without spaces (the log's): BrawlBonus} of the spells that give your characters stats for the brawl
    ("Give a character +10 Attack this brawl"), read off their card text."""
    text = re.compile(r"Give (a|your) [^.]*?\+(\d+)(?:/\+(\d+)| (Attack|Health)) this brawl\.(.*)")
    bonuses = {}
    for name, kind, words in zip(cardfile_df["Name"], cardfile_df["Type"], cardfile_df["Game Text"]):
        match = text.match(words) if kind == "Spell" and isinstance(words, str) else None
        if match:
            who, first, second, stat, rest = match.groups()
            attack, health = (int(first), int(second)) if second else \
                (int(first), 0) if stat == "Attack" else (0, int(first))
            bonuses[name.replace(' ', '')] = BrawlBonus(attack, health, "If you win" in rest, who == "your")
    return bonuses


@lru_cache(maxsize=1)
def character_tiers() -> dict:
    """{display name: tier (the card file's Level)} of the characters that can be bought (golden copies share the
    regular copy's tier)."""
    regular = cardfile_df[(cardfile_df["Type"] == "Character") & (cardfile_df["Golden or regular"] == "Regular")
                          & (cardfile_df["InPool"] == True)]  # noqa: E712 (a pandas comparison)
    return {name: int(level) for name, level in zip(regular["Name"], regular["Level"])}
