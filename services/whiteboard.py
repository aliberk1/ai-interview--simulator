"""Compact directed graph shared by the interview and the scorecard."""

import re


def describe(board):
    if not isinstance(board, dict):
        raise ValueError
    nodes, edges = board.get("nodes"), board.get("edges")
    if (
        not isinstance(nodes, list)
        or not 2 <= len(nodes) <= 24
        or not isinstance(edges, list)
        or not 1 <= len(edges) <= 60
    ):
        raise ValueError
    if not all(isinstance(n, str) and re.fullmatch(r"[\w][\w .-]{0,39}", n) for n in nodes):
        raise ValueError
    if len(set(nodes)) != len(nodes):
        raise ValueError
    links = []
    for edge in edges:
        if (
            not isinstance(edge, list)
            or len(edge) != 2
            or edge[0] == edge[1]
            or any(n not in nodes for n in edge)
        ):
            raise ValueError
        links.append(" → ".join(edge))
    return "Bileşenler: " + ", ".join(nodes) + ". Bağlantılar: " + "; ".join(dict.fromkeys(links))
