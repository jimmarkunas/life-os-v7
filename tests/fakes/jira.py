from lifeos.platform.jira.jira import JiraError


class FakeJira:
    def __init__(self, issues=None, **options):
        defaults = dict.fromkeys("handlers searches errors comments subtasks".split(), {})
        defaults.update(
            pages=None, status=None, sticky=False, fail_post=False, sprints=None, sprint_members=(), scrum=True, lag=0
        )
        defaults.update(options)
        sprints, members = defaults.pop("sprints"), defaults.pop("sprint_members")
        self.__dict__.update(defaults, calls=[], queries=[], issues=issues, log=[], next_id=900, posts=[], writes=[])
        self.handlers = dict(self.handlers or {})
        self.searches, self.errors, self.comments = self.searches or {}, self.errors or {}, self.comments or {}
        self.pages = None if self.pages is None else list(self.pages)
        self.subtasks = dict(self.subtasks or {})
        self._has_board = sprints is not None
        self.sprints_by_id = {item["id"]: dict(item) for item in (sprints or ())}
        self.members = {}
        for key, sprint_id, issue_status in members:
            self.members.setdefault(sprint_id, {})[key] = issue_status

    def _call(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        handler = self.handlers.get(name)
        return handler(self, *args, **kwargs) if handler else getattr(self, f"_{name}")(*args, **kwargs)

    def get(self, path, params=None):
        return self._call("get", path, params)

    def post(self, path, payload, retry=False):
        return self._call("post", path, payload, retry=retry)

    def put(self, path, payload, retry=False):
        return self._call("put", path, payload, retry=retry)

    def request(self, method, path, params=None, payload=None, retry=False):
        return self._call("request", method, path, params=params, payload=payload, retry=retry)

    def sprints(self, board_id, state):
        return self._call("sprints", board_id, state)

    def sprint(self, sprint_id):
        return self._call("sprint", sprint_id)

    def sprint_issues(self, sprint_id, jql, fields):
        return self._call("sprint_issues", sprint_id, jql, fields)

    def create_sprint(self, board_id, name, start, end):
        return self._call("create_sprint", board_id, name, start, end)

    def move_issues(self, sprint_id, keys):
        return self._call("move_issues", sprint_id, keys)

    def set_sprint_state(self, sprint_id, state):
        return self._call("set_sprint_state", sprint_id, state)

    def __getattr__(self, name):
        if name not in self.handlers and name not in {"get", "post", "put"} and not self._has_board:
            raise AttributeError(name)

        def call(*args, **kwargs):
            return self._call(name, *args, **kwargs)

        return call

    def board(self, board_id):
        return self._call("board", board_id)

    def _get(self, path, params=None):
        if path.endswith("/search/jql"):
            jql = params["jql"]
            self.queries.append(jql)
            if error := next((error for fragment, error in self.errors.items() if fragment in jql), None):
                raise error
            if self.pages is not None:
                return self.pages.pop(0)
            response = next((value for key, value in self.searches.items() if key in jql), self.issues)
            if response is not None:
                if not isinstance(response, dict):
                    response = (
                        [{"key": item} for item in response] if response and isinstance(response[0], str) else response
                    )
                return response if isinstance(response, dict) else {"issues": response, "isLast": True}
            raise AssertionError(f"Unexpected Jira query: {jql}")
        if path.endswith("/comment"):
            key = path.split("/")[-2]
            comments = self.comments.get(key, []) if isinstance(self.comments, dict) else self.comments
            if isinstance(comments, str):
                comments = [comments]
            if comments and isinstance(comments[0], str):
                comments = [{"body": self._doc(text)} for text in comments]
            return {"comments": list(reversed(comments)) if self.status is not None else comments}
        if self.status is None:
            raise AssertionError(f"Unexpected Jira path: {path}")
        return {"fields": {"status": {"name": self.status}}}

    def _post(self, path, payload, retry=False):
        if self.fail_post:
            raise JiraError("JIRA_HTTP_500")
        self.posts.append((path, payload))
        action = path.rsplit("/", 1)[-1]
        self.writes.append(action)
        if action == "comment":
            key = path.split("/")[-2]
            text = "\n".join(part["content"][0]["text"] for part in payload["body"]["content"])
            if isinstance(self.comments, dict):
                current = self.comments.setdefault(key, [])
                self.comments[key] = ([current] if isinstance(current, str) else current) + [text]
            else:
                self.comments.append(text)
        elif not self.sticky:
            self.status = "Done"
        return {}

    def _put(self, path, payload, retry=False):
        self.posts.append((path, payload))
        self.writes.append(path.rsplit("/", 1)[-1])
        return {}

    def _board(self, board_id):
        return {"type": "scrum" if self.scrum else "kanban", "name": "Synthetic Board"}

    def _sprints(self, board_id, state):
        return [dict(item) for item in self.sprints_by_id.values() if item["state"] == state]

    def _sprint(self, sprint_id):
        return dict(self.sprints_by_id[sprint_id])

    def _sprint_issues(self, sprint_id, jql, fields):
        done = "!= Done" in jql
        return [
            {
                "key": key,
                "fields": {"issuetype": {"subtask": True}, "parent": {"key": self.subtasks[key]}}
                if key in self.subtasks
                else {},
            }
            for key, status in self.members.get(sprint_id, {}).items()
            if status != "Done" or not done
        ]

    def _create_sprint(self, board_id, name, start, end):
        self.next_id += 1
        self.sprints_by_id[self.next_id] = dict(
            id=self.next_id, state="future", name=name, startDate=start.isoformat(), endDate=end.isoformat()
        )
        self.log.append("create")
        return {"id": self.next_id}

    def _move_issues(self, sprint_id, keys):
        self.log.append("move")
        if self.lag > 0:
            self.lag -= 1
            return
        keys = [*keys, *(child for child, parent in self.subtasks.items() if parent in keys)]
        moving = {}
        for old, items in self.members.items():
            moving.update({key: items.pop(key) for key in keys if key in items and old != sprint_id})
        self.members.setdefault(sprint_id, {}).update(moving)

    def _set_sprint_state(self, sprint_id, state):
        self.log.append(state)
        self.sprints_by_id[sprint_id]["state"] = state

    @staticmethod
    def _doc(text):
        return {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}
