"""Syntax colors for code blocks, via Pygments tokens mapped onto theme colors."""

from __future__ import annotations

from pygments.lexer import Lexer
from pygments.lexers import get_lexer_by_name
from pygments.lexers.special import TextLexer
from pygments.token import Comment, Keyword, Name, Number, String, _TokenType, is_token_subtype
from pygments.util import ClassNotFound

from plugins.renderer.slides.theme import RGB, Colors

Run = tuple[str, RGB]


def highlight(code: str, language: str, colors: Colors) -> list[list[Run]]:
    """One list of (text, color) runs per line of code."""
    lines: list[list[Run]] = [[]]
    for token_type, value in _lexer(language).get_tokens(code.rstrip("\n")):
        color = _color_for(token_type, colors)
        pieces = value.split("\n")
        for index, piece in enumerate(pieces):
            if index > 0:
                lines.append([])
            if piece:
                lines[-1].append((piece, color))
    return lines


def _lexer(language: str) -> Lexer:
    try:
        return get_lexer_by_name(language, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return TextLexer(stripnl=False, ensurenl=False)


def _color_for(token_type: _TokenType, colors: Colors) -> RGB:
    def is_a(*parents: _TokenType) -> bool:
        return any(is_token_subtype(token_type, parent) for parent in parents)

    if is_a(Comment):
        return colors.code_comment
    if is_a(String):
        return colors.code_string
    if is_a(Number):
        return colors.code_number
    if is_a(Keyword, Name.Builtin):
        return colors.code_keyword
    if is_a(Name.Function, Name.Class, Name.Decorator):
        return colors.code_function
    return colors.ink
