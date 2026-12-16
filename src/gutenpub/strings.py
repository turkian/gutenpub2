"""The words gutenpub adds to a book (page titles, credits, colophon), in English and French.

Keys are the same in every language. Text written into the book is escaped by the renderer,
so these strings are plain text; `{name}` placeholders are filled with str.format.
"""

from __future__ import annotations

from typing import Any

Strings = dict[str, Any]

STRINGS: dict[str, Strings] = {
    "en": {
        "cover": "Cover",
        "title_page": "Title page",
        "rights": "Rights",
        "contents": "Contents",
        "colophon": "About this edition",
        "by": "by",
        "landmarks": "Landmarks",
        "start": "Start of the book",
        "gutenberg": "Project Gutenberg eBook #{id}",
        "rights_text": (
            (
                "The text of this book is in the public domain in the United States. It comes from "
                "Project Gutenberg{ebook}."
            ),
            (
                "This is not an official Project Gutenberg edition: the layout was rebuilt for e-readers. "
                "Made for personal reading."
            ),
        ),
        "pg_page": "Project Gutenberg",
        "pg_lead": "This book comes from Project Gutenberg, the oldest digital library, made by volunteers.",
        "pg_fields": {
            "title": "Title",
            "author": "Author",
            "translator": "Translator",
            "editor": "Editor",
            "illustrator": "Illustrator",
            "original publication": "Original publication",
            "release date": "Release date",
            "updated": "Most recently updated",
            "ebook": "eBook",
            "credits": "Produced by",
        },
        "pg_licence_link": "The full Project Gutenberg License is at the end of this book.",
        "pg_licence_online": "The full Project Gutenberg License is online at {url}.",
        "pg_thanks": "Thank you to the volunteers who transcribed and proofread this text.",
        "pg_licence": "The Project Gutenberg License",
        "moved": "Kept on pages of their own: {pages}.",
        "moved_gutenberg": "the Project Gutenberg credits, after the cover",
        "moved_licence": "the Project Gutenberg License, at the end of the book",
        "cover_credit": "Cover image: {work}{artist}, {licence}. Source: {url}",
        "cover_text": "Cover: typographic, generated for this edition.",
        "cover_alt": "Cover of {title} by {author}",
        "cover_alt_art": ", with the image “{work}” by {artist}",
        "colophon_text": (
            "This edition was made with gutenpub from the plain-text file published by Project "
            "Gutenberg{ebook}. The text was not edited: hard-wrapped lines were joined into paragraphs, "
            "headings were rebuilt, and the following deliberate changes were made."
        ),
        "removals": "Removed from the source ({count} passages, {lines} non-blank lines):",
        "typography": "Typography profile “{name}”: {changes}.",
        "web_links": "Links to pages outside the book point to the web.",
    },
    "fr": {
        "cover": "Couverture",
        "title_page": "Page de titre",
        "rights": "Droits",
        "contents": "Table des matières",
        "colophon": "À propos de cette édition",
        "by": "par",
        "landmarks": "Repères",
        "start": "Début du livre",
        "gutenberg": "Livre numérique Project Gutenberg no {id}",
        "rights_text": (
            (
                "Le texte de ce livre est dans le domaine public aux États-Unis. Il provient du "
                "Project Gutenberg{ebook}."
            ),
            (
                "Ceci n’est pas une édition officielle du Project Gutenberg : la mise en page a été refaite "
                "pour les liseuses. Édition pour lecture personnelle."
            ),
        ),
        "pg_page": "Project Gutenberg",
        "pg_lead": "Ce livre provient du Project Gutenberg, la plus ancienne bibliothèque numérique, "
        "faite par des bénévoles.",
        "pg_fields": {
            "title": "Titre",
            "author": "Auteur",
            "translator": "Traduction",
            "editor": "Édition",
            "illustrator": "Illustrations",
            "original publication": "Publication originale",
            "release date": "Date de publication",
            "updated": "Dernière mise à jour",
            "ebook": "Livre numérique",
            "credits": "Réalisation",
        },
        "pg_licence_link": "La licence complète du Project Gutenberg figure à la fin de ce livre.",
        "pg_licence_online": "La licence complète du Project Gutenberg est en ligne : {url}.",
        "pg_thanks": "Merci aux bénévoles qui ont transcrit et relu ce texte.",
        "pg_licence": "Licence du Project Gutenberg",
        "moved": "Conservés sur des pages à part : {pages}.",
        "moved_gutenberg": "les crédits du Project Gutenberg, après la couverture",
        "moved_licence": "la licence du Project Gutenberg, à la fin du livre",
        "cover_credit": "Image de couverture : {work}{artist}, {licence}. Source : {url}",
        "cover_text": "Couverture typographique, créée pour cette édition.",
        "cover_alt": "Couverture de {title}, de {author}",
        "cover_alt_art": ", avec l’image « {work} » de {artist}",
        "colophon_text": (
            "Cette édition a été réalisée avec gutenpub à partir du fichier texte publié par le "
            "Project Gutenberg{ebook}. Le texte n’a pas été modifié : les lignes coupées ont été "
            "réunies en paragraphes, les titres reconstruits, et les changements suivants ont été faits."
        ),
        "removals": "Retiré de la source ({count} passages, {lines} lignes non vides) :",
        "typography": "Profil typographique « {name} » : {changes}.",
        "web_links": "Les liens vers des pages extérieures au livre mènent au web.",
    },
}


def strings_for(language: str) -> Strings:
    """French for any French tag (fr, fr-CA...), English otherwise."""
    return STRINGS["fr"] if language.lower().startswith("fr") else STRINGS["en"]
