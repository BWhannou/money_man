"""The shared look of the tables (Balance sheet, Cash flow): shaded group rows, ruled lines,
badges, cards and the colours of the three roles of money."""

import flet as ft

from .overview import GRID, TEXT_SECONDARY

GROUP_BG = "#ebebeb"
BADGE_BG = "#fdf0d5"  # amber: something to look at
BADGE_TEXT = "#8a5a00"
ROW_SPACING = 8

# Spending (living), saving (safety), investment (future freedom).
ROLE_COLORS = {"spending": "#e07b39", "saving": "#257de0", "investment": "#2a9d6f"}
ROLE_WORDS = {"spending": "living", "saving": "safety", "investment": "future freedom"}


def badge(text: str, tooltip: str | None = None) -> ft.Control:
    return ft.Container(
        ft.Text(text, size=11, color=BADGE_TEXT),
        bgcolor=BADGE_BG,
        border_radius=4,
        padding=ft.Padding.symmetric(horizontal=6, vertical=1),
        tooltip=tooltip,
    )


def dot(color: str, size: int = 9) -> ft.Control:
    return ft.Container(width=size, height=size, bgcolor=color, border_radius=size / 2)


def text_cell(
    text: str,
    width: int,
    *,
    bold: bool = False,
    muted: bool = False,
    right: bool = False,
    size: int = 13,
    color: str | None = None,
) -> ft.Control:
    """A fixed-width cell; ``right`` aligns it like an amount."""
    return ft.Container(
        ft.Text(
            text,
            size=size,
            weight=ft.FontWeight.W_600 if bold else None,
            color=TEXT_SECONDARY if muted else color,
            text_align=ft.TextAlign.RIGHT if right else ft.TextAlign.LEFT,
            no_wrap=True,
        ),
        width=width,
        alignment=ft.Alignment.CENTER_RIGHT if right else ft.Alignment.CENTER_LEFT,
    )


def header_row(cells: list[ft.Control], width: int) -> ft.Control:
    """Column titles: small and grey, ruled below."""
    return ft.Container(
        ft.Row(cells, spacing=ROW_SPACING),
        padding=ft.Padding.only(left=8, right=8, bottom=4, top=8),
        border=ft.Border.only(bottom=ft.BorderSide(1, GRID)),
        width=width,
    )


def group_row(cells: list[ft.Control], width: int) -> ft.Control:
    """A shaded row heading a group of lines, with its total."""
    return ft.Container(
        ft.Row(cells, spacing=ROW_SPACING),
        bgcolor=GROUP_BG,
        border_radius=4,
        padding=ft.Padding.symmetric(horizontal=8, vertical=6),
        margin=ft.Margin.only(top=6),
        width=width,
    )


def line_row(
    cells: list[ft.Control], width: int, indent: int = 0, subtotal: bool = False
) -> ft.Control:
    """One line, ruled below; a subtotal is also ruled above, darker."""
    return ft.Container(
        ft.Row(cells, spacing=ROW_SPACING),
        padding=ft.Padding.only(left=8 + indent, right=8, top=5, bottom=5),
        border=ft.Border.only(
            top=ft.BorderSide(1, "#b3b3b3") if subtotal else None,
            bottom=ft.BorderSide(1, GRID),
        ),
        width=width,
    )


def info(text: str) -> ft.Control:
    """A small (i) that explains on hover."""
    return ft.Container(ft.Icon(ft.Icons.INFO_OUTLINE, size=15, color=TEXT_SECONDARY), tooltip=text)


def warning(text: str) -> ft.Control:
    return ft.Row(
        [
            ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=15, color=BADGE_TEXT),
            ft.Text(text, size=12, color=BADGE_TEXT, expand=True),
        ],
        spacing=6,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )


def card(
    title: str, controls: list[ft.Control], width: int, about: str | None = None
) -> ft.Control:
    """A bordered box with a title (and an (i) explaining it)."""
    head: list[ft.Control] = [ft.Text(title, size=14, weight=ft.FontWeight.W_600)]
    if about:
        head.append(info(about))
    return ft.Container(
        ft.Column([ft.Row(head, spacing=6), *controls], spacing=4),
        border=ft.Border.all(1, GRID),
        border_radius=8,
        padding=14,
        margin=ft.Margin.only(top=12),
        width=width,
    )


def title_row(title: str, actions: list[ft.Control], width: int) -> ft.Control:
    """A section title with its buttons on the right."""
    return ft.Row(
        [
            ft.Text(title, size=16, weight=ft.FontWeight.W_600),
            ft.Row(actions, spacing=8),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        width=width,
    )
