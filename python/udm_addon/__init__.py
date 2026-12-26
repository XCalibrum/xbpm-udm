# SPDX-License-Identifier: Apache-2.0
"""UDM (Universal Device Manager): dodatek do XBPM. Trasy są pod ``/api/x/udm``."""

from __future__ import annotations

from typing import Any


def create(host: Any) -> Any:
    from udm_addon.api import create_router

    return create_router(host)
