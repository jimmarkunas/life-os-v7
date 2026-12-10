"""Shared in-memory Gmail client surface for tests."""


class FakeGmail:
    """Dispatch Gmail client methods to test handlers and simple mailbox state."""

    def __init__(self, handlers=None, **state):
        self.handlers = dict(handlers or {})
        self.results = {}
        self.messages = {}
        self.calls = []
        self.__dict__.update(state)

    def handle(self, name, handler):
        self.handlers[name] = handler
        return self

    def _call(self, name, *args, **kwargs):
        handler = self.handlers.get(name)
        if handler is not None:
            return handler(self, *args, **kwargs)
        default = getattr(self, f"_default_{name}", None)
        if default is not None:
            return default(*args, **kwargs)
        raise AssertionError(f"Unexpected Gmail operation: {name}")

    def label_id(self, name, create=False):
        return self._call("label_id", name, create)

    def list_ids(self, query, limit=5000):
        return self._call("list_ids", query, limit)

    def list_ids_complete(self, query, limit, **kwargs):
        return self._call("list_ids_complete", query, limit, **kwargs)

    def message(self, message_id):
        return self._call("message", message_id)

    def relabel(self, ids, add=(), remove=()):
        return self._call("relabel", ids, add, remove)

    def message_record(self, message_id, **kwargs):
        return self._call("message_record", message_id, **kwargs)

    def mail_record(self, message_id):
        return self._call("mail_record", message_id)

    def sent_record(self, message_id):
        return self._call("sent_record", message_id)

    def profile_address(self):
        return self._call("profile_address")

    def thread_sent(self, thread):
        return self._call("thread_sent", thread)

    def sender(self, message_id):
        return self._call("sender", message_id)

    def file_read(self, message_id, label_id):
        return self._call("file_read", message_id, label_id)

    def message_labels(self, message_id):
        return self._call("message_labels", message_id)

    def message_metadata(self, message_id):
        return self._call("message_metadata", message_id)

    def _default_label_id(self, name, create=False):
        return "LBL"

    def _default_list_ids(self, query, limit=5000):
        if self.results:
            return list(self.results.get(query, []))[:limit]
        return list(self.messages)[:limit]

    def _default_message(self, message_id):
        return self.messages[message_id]

    def _default_relabel(self, ids, add=(), remove=()):
        self.calls.append((list(ids), list(add), list(remove)))

    def __getattr__(self, name):
        if name not in self.handlers:
            raise AttributeError(name)

        def call(*args, **kwargs):
            return self._call(name, *args, **kwargs)

        return call
