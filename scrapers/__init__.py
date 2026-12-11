# -*- coding: utf-8 -*-
"""Registr scraperů rezervačních systémů."""

SCRAPERS = {}


def register(name):
    """Registruje třídu scraperu pod názvem rezervačního systému."""
    def wrap(cls):
        SCRAPERS[name] = cls
        return cls
    return wrap


# Načtení všech adaptérů, aby se automaticky zaregistrovaly do SCRAPERS
from . import (  # noqa: E402, F401
    bizzy,
    clubclassic,
    clubspire,
    fit4all,
    isportsystem,
    memberzone,
    reenio,
    sportoviste,
)
