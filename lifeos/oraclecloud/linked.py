"""Cell text that carries a link: a str that also knows its URL, so a (text, colour) segment keeps its two parts and
a link still counts as a difference when a cell is compared with what Notion holds."""


class Linked(str):
    url = ""

    def __new__(cls, text, url):
        self = super().__new__(cls, text)
        self.url = url
        return self

    def __eq__(self, other):
        return str.__eq__(self, other) and getattr(other, "url", "") == self.url

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return str.__hash__(self)

    def __add__(self, other):
        return str(self) + str(other)
