"""An account's server-side rules: Gmail filters, Outlook inbox rules. They're live on the server, so nothing is
kept here: every change goes straight there and the list is read again."""

import re
from email.utils import getaddresses

from rich.cells import cell_len
from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Checkbox, Footer, Input, OptionList, Select, Static
from textual.worker import get_current_worker

from ..cli import RULE_KEYS, describe_rule
from .base import CAUGHT, HELP, bad_addresses
from .modals import ConfirmModal, HelpScreen
from .widgets import Header, MailList, Status

CONDITIONS, ACTIONS = ("from", "to", "subject", "has"), ("move", "archive", "read", "delete", "forward")
NEW = {**dict.fromkeys(RULE_KEYS), **dict.fromkeys((*CONDITIONS, "label", "forward"), ()), "other": False}


def whole(e):
    """All of an error, where err() keeps its first line: a lapsed sign-in says what to run on the second."""
    return str(e).removeprefix("homer: ") or type(e).__name__


def split(text):
    return [v for v in re.split(r"\s+OR\s+", text.strip()) if v]


def label_name(name):
    """A label as the Gmail API spells it. IMAP lists them in its own UTF-7: R&D is R&-D, Café is Caf&AOk-."""
    return re.sub(r"&([^-]*)-", lambda m: f"+{m[1].replace(',', '/')}-".encode().decode("utf-7") if m[1] else "&", name)


def goes(r):
    """What a rule does: where the mail goes first, then everything else about it."""
    does = [r["move"]] if r["move"] else []
    does += [f"label {x}" if does else x for x in r["label"]]
    if r["label"] and not (r["move"] or r["archive"] or r["delete"]):
        does.append("label only")
    does += [word for k, word in (("archive", "archive"), ("delete", "delete"), ("read", "mark read")) if r[k]]
    does += [f"forward to {x}" for x in r["forward"]]
    does = does or ["nothing"]
    if r["name"] and r["name"].casefold() != does[0].casefold():
        does.append(f"“{r['name']}”")
    return does + ["off"] * (not r["enabled"]) + ["+ other settings"] * bool(r["other"])


def columns(width, *cells):
    table = Table.grid(padding=(0, 3, 0, 0), expand=True)
    table.add_column(width=width)
    table.add_column(ratio=1)
    table.add_row(*cells)
    return table


class Row:
    """A rule as a table row. Closed, it has two lines of senders and a count of the rest; open, all of them."""

    def __init__(self, rule, width, full=False):
        self.rule, self.width, self.full = rule, width, full

    def __rich_console__(self, console, options):
        first, *rest = goes(self.rule)
        who, room = [x.lower() for x in self.rule["from"]], max(options.max_width - self.width - 3, 10)

        def senders(n):
            left = len(who) - n
            return Text.assemble(", ".join(who[:n]), (f"  +{left} more" if left else "", "dim"))

        n = len(who)
        if not self.full and len(senders(n).wrap(console, room)) > 2:
            n = 1
            while len(senders(n + 1).wrap(console, room)) <= 2:
                n += 1
        conds = [Text.assemble((f"{k}: ", "dim"), " or ".join(self.rule[k])) for k in CONDITIONS[1:] if self.rule[k]]
        yield columns(self.width, Text.assemble((first, "bold"), *((f"\n{x}", "dim") for x in rest)),
                      Group(*([senders(n)] if who else []), *conds) if who or conds else Text("all mail", "dim"))


class RuleList(MailList):
    BINDINGS = [Binding("enter", "select", "edit")]


class Tick(Checkbox):
    """Textual draws the same X on or off and changes only its colour."""
    @property
    def BUTTON_INNER(self):
        return "X" if self.value else " "


class RulesScreen(Screen):
    BINDINGS = [Binding("n", "new", "new"), Binding("D", "delete", "delete"), Binding("ctrl+r", "reload", "reload"),
                Binding("escape,q", "dismiss", "back"), Binding("question_mark", "help", "help")]

    def __init__(self, acct):
        super().__init__()
        self.acct, self.rules, self.busy, self.width, self.open = acct, [], False, 0, None

    def compose(self):
        yield Header()
        yield Static(id="rulesnote")
        yield RuleList(id="rules")
        yield Status()
        yield Footer()

    def on_mount(self):
        self.query_one(Header).set(f"homer · {self.acct.label} · rules")
        self.query_one("#rules").focus()
        self.reload()

    def reload(self, rid=None):
        self.busy = True
        self.query_one(Status).say("Deleting the rule…" if rid else "Loading the rules…")
        self.load(rid)

    @work(thread=True, exclusive=True)
    def load(self, rid):
        """Delete rule rid, if one is given, then read the rules again."""
        worker, rules, error = get_current_worker(), self.rules, ""
        try:
            if rid:
                self.acct.call("rm_rule", rid)
            rules = None  # from here on, an error means there's no list to show
            rules = self.acct.call("rules_list")
        except CAUGHT as e:
            error = whole(e)
        self.app.call_from_thread(self.loaded, worker, rules, error)

    def loaded(self, worker, rules, error):
        if worker.is_cancelled:  # the window was closed, or a newer load is on its way
            return
        self.busy, self.rules = False, sorted(rules or [], key=lambda r: (not (r["move"] or r["label"]), goes(r)[0].casefold()))
        self.width = min(max((cell_len(x) for r in self.rules for x in goes(r)), default=0), 30)
        self.query_one("#rulesnote", Static).update(
            Group("Rules run on the server, on new mail as it comes in.\n",
                  columns(self.width, Text("Goes to", "dim"), Text("Senders", "dim"))) if rules else
            Text("No rules yet. n adds one." if rules is not None else f"Couldn't load the rules.\n\n{error}"))
        self.query_one(Status).say(f"! {error}" if error and rules is not None else "", True)
        lst = self.query_one("#rules", RuleList)
        keep = lst.highlighted or 0
        self.open = None
        lst.set_options([x for r in self.rules for x in (Row(r, self.width), None)][:-1])  # None draws a line
        lst.highlighted = min(keep, len(self.rules) - 1) if self.rules else None

    @on(OptionList.OptionHighlighted)
    def moved(self, event):
        """Open the row under the cursor, and close the one it left."""
        lst, at = event.option_list, event.option_list.highlighted
        if at == self.open:
            return
        for i in (self.open, at):
            if i is not None:
                lst.replace_option_prompt_at_index(i, Row(self.rules[i], self.width, i == at))
        self.open = at
        self.call_after_refresh(lst.scroll_to_highlight)

    def edit(self, rule=None):
        self.app.push_screen(RuleScreen(self.acct, rule), lambda ok: ok and self.reload())

    def action_new(self):
        self.edit()

    @on(OptionList.OptionSelected)
    def chosen(self, event):
        if not self.busy:  # a rule being reloaded may be gone, or have a new id
            self.edit(self.rules[event.option_index])

    def action_delete(self):
        at = self.query_one("#rules", RuleList).highlighted
        if at is not None and not self.busy:
            rule = self.rules[at]
            who = rule["from"]
            short = {**rule, "from": who if len(who) < 5 else [*who[:3], f"{len(who) - 3} more"]}
            text = Text(f"{describe_rule(short)}\n\nIt goes from the server too. Mail it already moved stays there.")
            self.app.push_screen(ConfirmModal("Delete this rule?", text), lambda ok: ok and self.reload(rule["id"]))

    def action_reload(self):
        if not self.busy:
            self.reload()

    def action_help(self):
        self.app.push_screen(HelpScreen("Keys · rules", HELP["rules"]))


class RuleScreen(Screen):
    """Add a rule, or change one. Only the fields you change are sent, so the parts of a rule that Homer has no
    field for stay as they are."""
    BINDINGS = [Binding("ctrl+s", "save", "save", priority=True), Binding("escape", "cancel", "cancel")]

    def __init__(self, acct, rule=None):
        super().__init__()
        self.acct, self.new, self.rule, self.saving = acct, rule is None, rule or NEW, False
        self.outlook = acct.acct.get("provider") == "outlook"
        self.texts = {k: " OR ".join(self.rule[k]) for k in CONDITIONS}
        self.texts.update(name=self.rule["name"] or "", forward=", ".join(self.rule["forward"]))
        self.ticks = {k: bool(self.rule[k]) for k in ("archive", "read", "delete")}
        if self.outlook:  # archiving is a move to the Archive folder there
            del self.ticks["archive"]
        else:  # Gmail filters have no names
            del self.texts["name"]
        self.filled = self.parse(self.texts, self.rule["move"] or "", self.ticks)

    @staticmethod
    def parse(texts, move, ticks):
        """What's in the form, as Homer's rule keys."""
        out = {k: split(texts[k]) for k in CONDITIONS}
        out["forward"] = [a for _, a in getaddresses([texts["forward"].strip(" ,")]) if a]
        if "name" in texts:
            out["name"] = texts["name"].strip()
        return {**out, "move": move, **ticks}

    def compose(self):
        def field(label, widget):
            return Horizontal(Static(label, classes="label"), widget, classes="field")

        def text(label, k):
            return field(label, Input(self.texts[k], select_on_focus=False, id=k))

        move = self.rule["move"]
        yield Header()
        with VerticalScroll(id="ruleform", can_focus=False):
            if self.outlook:
                yield text("Name", "name")
            yield Static("\nMail that matches every field you fill in. For several values in one field, put OR between "
                         "them: a@x.com OR b@x.com", classes="rulehead")
            yield text("From", "from")
            yield text("To", "to")
            yield text("Subject", "subject")
            yield text("Has words", "has")
            yield Static("\nWhat happens to it", classes="rulehead")
            yield field("Move to", Select([(Text(move), move)] if move else [], prompt="(stays where it is)",
                                          value=move or Select.NULL, compact=True, id="move"))
            yield text("Forward to", "forward")
            for k, label in (("archive", "Archive: skip the inbox"), ("read", "Mark read"), ("delete", "Delete")):
                if k in self.ticks:
                    yield field("", Tick(label, self.ticks[k], compact=True, id=k))
        yield Status()
        yield Footer()

    def on_mount(self):
        self.query_one(Header).set(f"homer · {self.acct.label} · rules › {'new rule' if self.new else 'edit'}")
        self.query_one("#from").focus()
        self.load()

    @work(thread=True)
    def load(self):
        worker, names, error = get_current_worker(), [], ""
        try:
            names = self.acct.call("folders")
        except CAUGHT as e:
            error = whole(e)
        self.app.call_from_thread(self.loaded, worker, names, error)

    def loaded(self, worker, names, error):
        if worker.is_cancelled:
            return
        if error:
            self.say(f"Couldn't load the folders for Move to: {error}")
        if not self.outlook:  # only labels you made can be a filter's target
            names = [label_name(n) for n in names if n.upper() != "INBOX" and not n.startswith("[Gmail]")]
        box = self.query_one("#move", Select)
        picked, now = box.value, self.rule["move"]
        if now and now not in names:  # nested, or deleted since: keep it, so saving another field leaves it alone
            names = [now, *names]
        box.set_options([(Text(n), n) for n in names])
        box.value = picked

    def say(self, problem):
        self.query_one(Status).say(f"! {problem}", True)

    @on(Input.Submitted)
    def submitted(self):
        self.focus_next()

    def problem(self, now, forward):
        """Why this can't be saved, or None. A rule left without conditions would apply to all mail; one that never
        had any that Homer shows can still be changed, since the ones Homer doesn't show are still on it."""
        was = self.filled
        forward = forward.strip(" ,")
        if forward != self.texts["forward"]:
            bad = bad_addresses(forward)
            if bad or forward and not now["forward"]:  # what it can't read at all comes back as nothing
                return f"{', '.join(bad) or forward} doesn't look like an address. Put commas between several"
            if len(now["forward"]) > 1 and not self.outlook:
                return "A Gmail filter can forward to one address only"
        if not any(now[k] for k in CONDITIONS) and (self.new or any(was[k] for k in CONDITIONS)):
            return "Fill in From, To, Subject or Has words. Without one the rule would apply to all mail"
        if not (any(now.get(k) for k in ACTIONS) or self.rule["label"]) and (
                self.new or any(was.get(k) for k in ACTIONS)):
            return "Say what happens to the mail: move it, forward it, or tick something"
        if was.get("name") and not now["name"]:
            return "The rule needs a name"
        return None

    def action_save(self):
        if self.saving:  # a second add would make a second rule
            return
        texts = {k: self.query_one(f"#{k}", Input).value for k in self.texts}
        now = self.parse(texts, self.query_one("#move", Select).selection or "",
                         {k: self.query_one(f"#{k}", Checkbox).value for k in self.ticks})
        problem = self.problem(now, texts["forward"])
        if problem:
            self.say(problem)
            return
        changes = {k: now[k] if k in now and now[k] != self.filled[k] else None for k in RULE_KEYS}
        if all(v is None for v in changes.values()):
            self.query_one(Status).say("Nothing changed, so there's nothing to save")
            return
        self.saving = True
        self.query_one(Status).say("Saving…")
        self.send(changes)

    @work(thread=True)
    def send(self, changes):
        worker, error = get_current_worker(), ""
        try:
            self.acct.call("add_rule", changes) if self.new else self.acct.call("edit_rule", self.rule["id"], changes)
        except CAUGHT as e:
            error = whole(e)
        self.app.call_from_thread(self.saved, worker, error)

    def saved(self, worker, error):
        if worker.is_cancelled:
            return
        if error:
            self.saving = False
            self.say(error)
        elif self.is_active:
            self.dismiss(True)
        else:  # ctrl+t or ctrl+q put a window over this one; only the top one can be closed
            self.set_timer(0.2, lambda: self.saved(worker, error))

    def action_cancel(self):
        if not self.saving:  # it can't be called back, and the list has to show what came of it
            self.dismiss(False)
