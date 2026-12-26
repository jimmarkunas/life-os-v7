"""The memory statements the people loader copies into the graph, in one place.

The loader (graph_people_sources) reads memory with these patterns to make a link; the gateway reads live memory with the same
patterns to check that a served memory-copied link is still stated, so the two cannot drift."""

import re

_MEMORY_RELATION = re.compile(
    r"^(?P<name>[A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+)+)\s+"
    r"(?P<verb>works|worked)\s+(?P<prep>at|for)\s+"
    r"(?P<company>[A-Z][A-Za-z0-9&.,'() -]{1,79})[.!]?$"
)
# Jim's own quoted words in a stored [decision]: 'Jim: "<Full Name> is my [business partner/]co-founder at <Company>[, and I've worked for him ...]"'
_MEMORY_JIM_QUOTE = re.compile(r'^\[decision\][^"]*\bJim: "(?P<quote>[^"]{1,400})"')
_MEMORY_CO_FOUNDER = re.compile(
    r"^(?P<name>[A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+)+) is my (?P<role>(?:[a-z ]+/)?co-founder) (?:at|of) "
    r"(?P<company>[A-Z][A-Za-z0-9&.'-]*(?: [A-Z][A-Za-z0-9&.'-]*){0,5})"
)


LINK_OF = {"works_at": "WORKS_AT", "worked_for": "WORKED_FOR", "co_founder_of": "CO_FOUNDER_OF"}


def memory_statement(text):
    """-> {"name", "kind", "company", "rel"} when one memory text is, word for word, a statement this loader copies into the
    graph (an explicit employment sentence, or Jim's own quoted co-founder words in a [decision]); else None. The graph
    check on a served memory-copied link reads live texts with this same function, so a text the loader would never have
    copied (`Pat Doe no longer works at Acme`) cannot keep a link alive."""
    text = " ".join(str(text).split())
    match = _MEMORY_RELATION.fullmatch(text)
    if match:
        name, verb, prep, company = match.group("name", "verb", "prep", "company")
        return {
            "name": name,
            "kind": "works_at" if verb == "works" else "worked_for",
            "company": company,
            "rel": f"{verb} {prep}",
        }
    quote = _MEMORY_JIM_QUOTE.match(text)
    match = quote and _MEMORY_CO_FOUNDER.match(quote["quote"])
    if not match:
        return None
    company = match["company"]  # "I've worked for him" says where Jim worked, never that the person left
    return {"name": match["name"], "kind": "co_founder_of", "company": company, "rel": f"{match['role']} at {company}"}
