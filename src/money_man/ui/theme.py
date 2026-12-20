"""The app's look, in one place: every screen takes its colours and text sizes from here.

- Pumpkin is the app's own colour: the menu, the buttons, the fields (the Material theme).
- Blue is a rise and red a fall, a loss or a warning, on every screen; the sign is always
  written too, so the colour is never the only cue.
- Green and amber are statuses (done, on track; something to look at), not changes.
"""

import flet as ft

PUMPKIN = "#c0561a"  # deep enough for white text on it (4.6:1)
PUMPKIN_LIGHT = "#fbe3d3"  # the menu's selected item, tints
PUMPKIN_DARK = "#7a3510"  # text on the light tint

RISE = "#1b64be"  # a change that raises net worth
FALL = "#b3261e"  # a fall, a loss, a warning, an error
OK = "#1b7f3b"  # done, on track, reached

SURFACE = "#ffffff"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"

# The text scale: nothing else.
TITLE, SECTION, ROW_TITLE, BODY, NOTE, CAPTION = 22, 16, 14, 13, 12, 11
KPI = 22  # the number of a tile
HERO = 28  # the one main figure of a screen (net worth, after-tax income)
TILE_BORDER = "#d9d9d9"


def tile_box(content: ft.Control, border: str = TILE_BORDER, **kwargs) -> ft.Container:
    """The one look of a summary tile: white, a thin border, rounded."""
    return ft.Container(
        content,
        border=ft.Border.all(1, border),
        border_radius=8,
        padding=ft.Padding.symmetric(horizontal=14, vertical=10),
        **kwargs,
    )


def change_color(amount: float) -> str:
    """Blue for a rise, red for a fall, the text colour for nothing."""
    return RISE if amount > 0 else FALL if amount < 0 else TEXT_PRIMARY


def app_theme() -> ft.Theme:
    return ft.Theme(
        color_scheme_seed=PUMPKIN,
        color_scheme=ft.ColorScheme(
            primary=PUMPKIN,
            on_primary="#ffffff",
            secondary_container=PUMPKIN_LIGHT,
            on_secondary_container=PUMPKIN_DARK,
            error=FALL,
        ),
    )
