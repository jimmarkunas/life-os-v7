"""Cell text that carries its link, so a link counts as a difference when cells are compared."""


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
