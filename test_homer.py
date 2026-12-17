"""Offline self-check: python3 test_homer.py"""
import email
import email.policy
import re
import tempfile
from pathlib import Path

from homer import common as homer

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    pdf = tmp / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake\x00\xff")

    msg = homer.build_message({"email": "me@example.com"}, ["a@x.com", "b@x.com"], ["c@x.com"], ["d@x.com"],
                              "Héllo", "body text\n", [pdf])
    parsed = email.message_from_bytes(msg.as_bytes(), policy=email.policy.default)
    assert parsed["To"] == "a@x.com, b@x.com" and parsed["Subject"] == "Héllo"
    assert parsed["Bcc"] == "d@x.com"
    assert homer.body_text(parsed).strip() == "body text"

    parts = homer.attachments(parsed)
    assert [p.get_filename() for p in parts] == ["report.pdf"]
    assert parts[0].get_content_type() == "application/pdf"

    out = tmp / "out"
    first = homer.save_attachments(parts, out)
    second = homer.save_attachments(parts, out)  # must not overwrite
    assert first[0].read_bytes() == pdf.read_bytes()
    assert second[0].name == "report-1.pdf"

    # path traversal in a received filename stays inside the target dir
    evil = email.message_from_bytes(
        b'Content-Type: text/plain\r\nContent-Disposition: attachment; filename="../../evil.txt"\r\n\r\nx',
        policy=email.policy.default)
    assert homer.save_attachments([evil], out)[0].parent == out

    msg = homer.build_message({"email": "me@example.com"}, ["a@x.com"], [], [], "s",
                              '<p>Hi</p><p><a href="https://github.com/rirzoo/homer">homer</a></p>', [pdf], html=True)
    parsed = email.message_from_bytes(msg.as_bytes(), policy=email.policy.default)
    assert 'href="https://github.com/rirzoo/homer"' in parsed.get_body(("html",)).get_content()
    assert parsed.get_body(("plain",)).get_content().strip() == "Hi\nhomer"
    assert [p.get_filename() for p in homer.attachments(parsed)] == ["report.pdf"]

    # S3: the cache and config folders are closed to other users, including ones made before the fix
    homer.PRIVATE = (tmp / "cache" / "homer", tmp / "config")
    homer.PRIVATE[1].mkdir(mode=0o755)
    homer.private_dirs()
    assert all(d.stat().st_mode & 0o777 == 0o700 for d in homer.PRIVATE)

assert homer.html_to_text("<style>x{}</style><p>Hi&nbsp;there</p><p>bye</p>") == "Hi there\nbye"
print("ok")

# reply: recipients, subject, quoting, threading headers
orig = email.message_from_bytes(
    b"From: Bob <bob@x.com>\r\nTo: me@example.com, carol@x.com\r\nCc: dave@x.com\r\nSubject: Plans\r\n"
    b"Date: Sun, 11 Oct 2026 10:00:00 +0530\r\nMessage-ID: <m2@x.com>\r\nReferences: <m1@x.com>\r\n\r\nSee you\r\n",
    policy=email.policy.default)
r = homer.build_reply({"email": "Me@Example.com"}, orig, "Sure")
assert (r["To"], r["Cc"], r["Subject"]) == ("Bob <bob@x.com>", None, "Re: Plans")
assert r["In-Reply-To"] == "<m2@x.com>" and r["References"] == "<m1@x.com> <m2@x.com>"
assert homer.body_text(r).startswith("Sure\n\nOn Sun, 11 Oct 2026") and "> See you" in homer.body_text(r)
ra = homer.build_reply({"email": "me@example.com"}, orig, "Sure", reply_all=True)
assert ra["Cc"] == "carol@x.com, dave@x.com"  # me excluded, no duplicates
mine = email.message_from_bytes(b"From: me@example.com\r\nTo: bob@x.com\r\nSubject: Re: Plans\r\n\r\nhi\r\n",
                                policy=email.policy.default)
rm = homer.build_reply({"email": "me@example.com"}, mine, "again")
assert (rm["To"], rm["Subject"]) == ("bob@x.com", "Re: Plans")  # follow-up to own mail goes to its recipients
print("reply ok")

# HTML reply: HTML part quotes the original's HTML body, plain copy keeps "> " quoting
horig = email.message_from_bytes(
    b"From: Bob <bob@x.com>\r\nTo: me@example.com\r\nSubject: Hi\r\nMessage-ID: <h1@x.com>\r\n"
    b"Content-Type: text/html\r\n\r\n<html><head><style>p{}</style></head><body><p>See <b>you</b></p></body></html>\r\n",
    policy=email.policy.default)
hr = homer.build_reply({"email": "me@example.com"}, horig, '<p>Sure, <a href="https://x.com">here</a></p>', html=True)
page = hr.get_body(("html",)).get_content()
assert '<a href="https://x.com">here</a>' in page and "<blockquote" in page and "<p>See <b>you</b></p>" in page
assert "<style>" not in page  # only the original's <body> is quoted
assert hr.get_body(("plain",)).get_content().startswith("Sure, here\n\nOn ") and "> See you" in hr.get_body(("plain",)).get_content()
assert hr["In-Reply-To"] == "<h1@x.com>"
pr = homer.build_reply({"email": "me@example.com"}, orig, "<p>ok</p>", html=True)  # plain-text original
assert "See you" in pr.get_body(("html",)).get_content()
print("html reply ok")

# forward: subject, header block, original body, original attachments carried over
fo = email.message_from_bytes(
    b"From: Bob <bob@x.com>\r\nTo: me@example.com\r\nSubject: Report\r\nDate: Sun, 11 Oct 2026 10:00:00 +0530\r\n"
    b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: text/plain\r\n\r\n"
    b"Numbers inside\r\n--B\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename=q3.pdf\r\n"
    b"Content-Transfer-Encoding: base64\r\n\r\nJVBERi0=\r\n--B--\r\n", policy=email.policy.default)
me = {"email": "me@example.com"}
f = email.message_from_bytes(homer.build_forward(me, fo, ["carol@x.com"], [], [], "FYI").as_bytes(),
                             policy=email.policy.default)
assert (f["To"], f["Subject"], f["In-Reply-To"]) == ("carol@x.com", "Fwd: Report", None)
t = homer.body_text(f)
assert t.startswith("FYI\n\n---------- Forwarded message") and "From: Bob <bob@x.com>" in t and "Numbers inside" in t
assert [(p.get_filename(), p.get_payload(decode=True)) for p in homer.attachments(f)] == [("q3.pdf", b"%PDF-")]
assert homer.body_text(homer.build_forward(me, fo, ["c@x.com"], [], [])).startswith("----------")  # no note
assert homer.build_forward(me, f, ["c@x.com"], [], [])["Subject"] == "Fwd: Report"  # no "Fwd: Fwd:"
page = homer.build_forward(me, horig, ["c@x.com"], [], [], "<p>look</p>", html=True).get_body(("html",)).get_content()
assert "<p>See <b>you</b></p>" in page and "From: Bob &lt;bob@x.com&gt;" in page
print("forward ok")

# cid: images in an HTML original stay inline in HTML forwards and replies; other attachments stay attachments
img = email.message.EmailMessage()
img["From"], img["Subject"] = "Bob <bob@x.com>", "Pic"
img.set_content("see pic")
img.add_alternative('<html><body><p>Look <img src="cid:dot@x"></p></body></html>', subtype="html")
img.get_body(("html",)).add_related(b"\x89PNG", "image", "png", cid="<dot@x>", filename="dot.png")
img.add_attachment(b"%PDF-", maintype="application", subtype="pdf", filename="q3.pdf")
img = email.message_from_bytes(img.as_bytes(), policy=email.policy.default)
for out in (homer.build_forward(me, img, ["c@x.com"], [], [], "<p>fyi</p>", html=True),
            homer.build_reply(me, img, "<p>nice</p>", html=True)):
    out = email.message_from_bytes(out.as_bytes(), policy=email.policy.default)
    assert 'src="cid:dot@x"' in out.get_body(("html",)).get_content()
    rel = next(p for p in out.walk() if p["Content-ID"] == "<dot@x>")
    assert rel.get_payload(decode=True) == b"\x89PNG" and rel.get_content_disposition() == "inline"
assert [p.get_filename() for p in homer.attachments(out)] == ["dot.png"]  # reply: only the inline image
fw = homer.build_forward(me, img, ["c@x.com"], [], [], "<p>fyi</p>", html=True)
assert sorted(p.get_filename() for p in homer.attachments(fw)) == ["dot.png", "q3.pdf"]  # image once, not twice
plain = homer.build_forward(me, img, ["c@x.com"], [], [])  # text forward: images come as plain attachments
assert sorted(p.get_filename() for p in homer.attachments(plain)) == ["dot.png", "q3.pdf"]

# --attached: original goes whole as message/rfc822, note is the body
at = homer.build_forward(me, img, ["c@x.com"], [], [], "see attached", attached=True)
at = email.message_from_bytes(at.as_bytes(), policy=email.policy.default)
assert at["Subject"] == "Fwd: Pic" and homer.body_text(at).strip() == "see attached"
eml = next(p for p in at.walk() if p.get_content_type() == "message/rfc822")
assert eml.get_filename() == "Pic.eml"
inner = eml.get_content()
assert inner["From"] == "Bob <bob@x.com>" and "cid:dot@x" in inner.get_body(("html",)).get_content()
assert sorted(p.get_filename() for p in homer.attachments(inner)) == ["dot.png", "q3.pdf"]
assert homer.build_forward(me, fo, ["c@x.com"], [], [], attached=True).get_body(("plain",)) is not None  # no note
print("inline images + attached forward ok")

# backends: one cached connection per account, one call at a time, reconnect once when it drops
import imaplib  # noqa: E402
import json  # noqa: E402
import smtplib  # noqa: E402
import ssl  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from homer import gmail, outlook  # noqa: E402


class FakeIMAP:
    made = live = peak = 0

    def __init__(self):
        FakeIMAP.made += 1
        self.dead = False

    def list(self):
        FakeIMAP.live += 1
        FakeIMAP.peak = max(FakeIMAP.peak, FakeIMAP.live)
        time.sleep(0.02)
        FakeIMAP.live -= 1
        if self.dead:
            raise imaplib.IMAP4.abort("socket closed")
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"']

    def shutdown(self):
        pass


# S1: IMAP and SMTP check the server's certificate and name
contexts, real = [], (imaplib.IMAP4_SSL, smtplib.SMTP, gmail._password)


class FakeTLS:
    capabilities = ()

    def __init__(self, *a, ssl_context=None, **k):
        contexts.extend([ssl_context] if a[0] == "imap.gmail.com" else [])

    def login(self, *a, **k):
        pass

    def starttls(self, context=None):
        contexts.append(context)

    send_message = login
    __enter__ = lambda self: self
    __exit__ = lambda self, *a: None


imaplib.IMAP4_SSL = smtplib.SMTP = FakeTLS
gmail._password = lambda name: "pw"
gmail._connect("t", {"email": "me@x.com"})
gmail.send("t", {"email": "me@x.com"}, None, [])
imaplib.IMAP4_SSL, smtplib.SMTP, gmail._password = real
assert len(contexts) == 2 and all(c.verify_mode == ssl.CERT_REQUIRED and c.check_hostname for c in contexts)

gmail._connect = lambda name, acct: FakeIMAP()
got = []
threads = [threading.Thread(target=lambda: got.append(gmail.folders("t", {}))) for _ in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()
assert got == [["INBOX"]] * 4 and FakeIMAP.peak == 1 and FakeIMAP.made == 1
gmail._sessions["t"].m.dead = True  # server dropped the connection
assert gmail.folders("t", {}) == ["INBOX"] and FakeIMAP.made == 2


class FakeFolders(FakeIMAP):  # rmdir: Gmail only drops a label, other servers would delete the mail too
    count, deleted = b"3", []
    __enter__ = lambda self: self
    __exit__ = lambda self, *a: None
    select = lambda self, folder, readonly=False: ("OK", [self.count])
    close = lambda self: None
    delete = lambda self, folder: FakeFolders.deleted.append(folder) or ("OK", [b""])


gmail._connect = lambda name, acct: FakeFolders()
assert "All Mail" in gmail.rmdir("t", {}, "Old") and FakeFolders.deleted == ['"Old"']  # Gmail: no count check
try:
    gmail.rmdir("t", {"imap": "imap.example.com"}, "Full")
    raise AssertionError("deleted a folder that still held mail")
except SystemExit as e:
    assert "still holds 3 messages" in str(e) and FakeFolders.deleted == ['"Old"']
FakeFolders.count = b"0"
assert gmail.rmdir("t", {"imap": "imap.example.com"}, "Empty") == "" and FakeFolders.deleted[-1] == '"Empty"'
gmail._connect = lambda name, acct: FakeIMAP()

calls = []


class FakeConn:
    made = 0

    def __init__(self, host, timeout):
        FakeConn.made += 1

    def request(self, method, path, data, headers):
        calls.append(headers["Authorization"])

    def getresponse(self):
        return type("R", (), {"status": 401 if len(calls) == 1 else 200, "read": lambda self: b"{}"})()

    def close(self):
        pass


outlook.http.client.HTTPSConnection = FakeConn
tokens = iter(["old", "new"])
outlook.access_token = lambda name, acct: outlook._tokens.get(name) or outlook._tokens.setdefault(name, next(tokens))
assert outlook._graph("t", {}, "/me") == b"{}" and calls == ["Bearer old", "Bearer new"]  # expired token refreshed
assert outlook._graph("t", {}, "/me") == b"{}" and FakeConn.made == 1  # keep-alive connection reused

with tempfile.TemporaryDirectory() as tmp:
    outlook.ID_CACHE = Path(tmp)
    outlook._graph = lambda *a, **k: json.dumps({"value": [
        {"id": "AAMk1", "isRead": False, "receivedDateTime": "2026-10-11T10:00:00Z", "subject": "s"}]}).encode()
    assert outlook.list_messages("t", {}, "inbox", 5, False, None, ids=True)[0][0] == "AAMk1"
    assert not any(Path(tmp).iterdir())  # ids=True leaves the agents' ids alone
    (Path(tmp) / "t.json").write_text('["old-row-numbers"]')  # what older Homer wrote
    ref = outlook.list_messages("t", {}, "inbox", 5, False, None)[0][0]
    assert len(ref) == 8 and int(ref, 16) >= 0 and outlook._resolve("t", ref) == "AAMk1"
    outlook._graph = lambda *a, **k: json.dumps({"value": [
        {"id": "AAMk2", "isRead": True, "receivedDateTime": "2026-10-12T10:00:00Z", "subject": "t"}]}).encode()
    outlook.list_messages("t", {}, "sentitems", 5, False, None)
    assert outlook._resolve("t", ref) == "AAMk1"  # a later list doesn't take the first one's ids away
    assert outlook._resolve("t", "A" * 40) == "A" * 40  # a full Graph id passes through
    try:
        outlook._resolve("t", "3")
        raise AssertionError("an unknown short id should die")
    except SystemExit as e:
        assert "recent listings" in str(e)
    outlook.KEEP_IDS = 1
    outlook.list_messages("t", {}, "sentitems", 5, False, None)
    assert list(json.loads((Path(tmp) / "t.json").read_text()).values()) == ["AAMk2"]  # the oldest go first
print("backend sessions ok")

# TUI data side: search syntax, conversations, the catch-all Archive, folder map, footer, dates
import asyncio  # noqa: E402
import types  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from homer import store  # noqa: E402

q = homer.parse_query('from:"Kavitha Das" has:attachment is:unread after:2026-09-01 exam http://x.com/a')
assert q["from"] == ["Kavitha Das"] and q["attachment"] and q["unread"] and q["words"] == ["exam", "http://x.com/a"]
assert gmail._gmail_raw(q) == 'from:"Kavitha Das" is:unread has:attachment after:2026/09/01 "exam" "http://x.com/a"'
assert outlook._kql(q) == 'from:"Kavitha Das" hasAttachments:true received>=2026-09-01 exam http://x.com/a'
for bad in ("before:yesterdy", "is:starred", 'from:"open'):
    try:
        homer.parse_query(bad)
        raise AssertionError(bad)
    except ValueError:
        pass
assert gmail._uid_set("5:7,9") == ["5", "6", "7", "9"]


def row(i, folder, addr, thread, when, unread=False, msgid=None, to=("", "a@x.com"), labels=()):
    return {"id": str(i), "folder": folder, "unread": unread, "when": when, "name": "", "addr": addr,
            "to": [list(to)], "subject": f"s{thread}", "msgid": msgid or f"<{i}@x>", "thread": thread,
            "attach": False, "labels": list(labels)}


mine = {"me@x.com"}
msgs = [row(1, "INBOX", "a@x.com", "t1", "2026-10-11T10:00:00+05:30", unread=True),
        row(2, "Sent", "me@x.com", "t1", "2026-10-11T05:00:00+00:00"),  # 10:30 in India: after mail 1
        row(3, "INBOX", "me@x.com", "t2", "2026-10-10T10:00:00+00:00", msgid="<self@x>"),
        row(4, "Sent", "me@x.com", "t2", "2026-10-10T10:00:00+00:00", msgid="<self@x>"),
        row(5, "Sent", "me@x.com", "t3", "2026-10-09T10:00:00+00:00", to=("Amit", "p@x.com"))]
cs = store.conversations(msgs, mine)
assert [c["key"] for c in cs] == ["t1", "t2", "t3"] and cs[0]["unread"]
assert [m["id"] for m in cs[0]["msgs"]] == ["1", "2"]  # time zones compared, not strings
assert cs[1]["msgs"][0]["locs"] == [["INBOX", "3"], ["Sent", "4"]]  # mail to yourself: one mail, both places
assert cs[2]["who"] == "To Amit" and cs[2]["mine"]
assert len(store.conversations(msgs, mine, single=True)) == 4

with tempfile.TemporaryDirectory() as tmp:
    store.CACHE, store.FOLDERS_FILE = Path(tmp) / "cache", Path(tmp) / "folders.toml"
    special = {r"\Inbox": "INBOX", r"\Sent": "[Gmail]/Sent Mail", r"\All": "[Gmail]/All Mail",
               r"\Drafts": "[Gmail]/Drafts", r"\Trash": "[Gmail]/Bin"}
    allmail = [row(10, "[Gmail]/All Mail", "a@x.com", "t1", None, labels=[r"\Inbox"]),
               row(11, "[Gmail]/All Mail", "a@x.com", "t9", None),
               row(12, "[Gmail]/All Mail", "a@x.com", "t8", None, labels=["Travels/2026"]),
               row(13, "[Gmail]/All Mail", "me@x.com", "t7", None, labels=[r"\Draft"])]
    fake = types.SimpleNamespace(special_folders=lambda n, a: special,
                                 summaries=lambda n, a, f, k, q=None: allmail if f == "[Gmail]/All Mail" else [])
    acct = store.Account("g", {"email": "me@x.com"}, fake, store.load_maps())
    acct.load_special()
    assert acct.folders()["Mailbox"] == ["INBOX", "[Gmail]/Sent Mail"] and acct.target("Archive") == "[Gmail]/All Mail"
    acct.set_sources("Travels", ["Travels/2026"])
    assert [m["thread"] for m in acct.fetch("Archive", 50)] == ["t9"]  # inbox, own-folder and draft mail stay out
    assert store.load_maps() == {"g": {"Travels": ["Travels/2026"]}}  # the TOML homer writes reads back
    acct.rename("Travels", "Uni")
    assert acct.custom() == ["Uni"]
    acct.delete("Uni")
    assert acct.custom() == []
    acct.set_sources("Mailbox", ["INBOX"])
    acct.set_sources("Mailbox", [])  # nothing ticked: back to homer's default
    assert acct.folders()["Mailbox"] == ["INBOX", "[Gmail]/Sent Mail"]
    acct.set_sources("Feed", [])  # your own folder can stay, fed by nothing
    assert acct.folders()["Feed"] == [] and acct.fetch("Feed", 50) == []
    store.STATE_FILE = Path(tmp) / "tui.toml"
    store.save_state({"theme": "nord", "names": {"g": "Work \"mail\""}})
    assert store.load_state() == {"theme": "nord", "names": {"g": "Work \"mail\""}}

html, plain = store.with_footer("Hi <Bob>,\n\nsee https://x.com/a.\n")
assert html == '<p>Hi &lt;Bob&gt;,</p>\n<p>see <a href="https://x.com/a">https://x.com/a</a>.</p>\n' + store.FOOTER_HTML
assert plain.endswith("\n\nSent with homer (https://github.com/rirzoo/homer)")
assert store.strip_footer(plain) == "Hi <Bob>,\n\nsee https://x.com/a."
r = store.build_outgoing({"email": "me@example.com"}, "reply", orig, ["Bob <bob@x.com>"], [], ["z@x.com"],
                         "Re: Plans", "Sure", [])
text = r.get_body(("plain",)).get_content()
assert text.index("Sent with homer (") < text.index("wrote:")  # footer ends your text, quote below (docs/ISSUES.md I1)
assert store.FOOTER_HTML in r.get_body(("html",)).get_content() and r["Bcc"] == "z@x.com"
assert r["In-Reply-To"] == "<m2@x.com>" and r["To"] == "Bob <bob@x.com>"

now = datetime(2026, 10, 11, 6, 0, tzinfo=timezone.utc)
assert [store.short_when(now - d, now) for d in (timedelta(seconds=20), timedelta(minutes=5))] == ["now", "5m"]
assert store.short_when(datetime(2026, 3, 3, 6, 0, tzinfo=timezone.utc), now) == "3 Mar"
assert store.short_when(datetime(2025, 3, 3, 6, 0, tzinfo=timezone.utc), now) == "3 Mar 25"
print("tui data ok")

# rules: native <-> Homer's rule dict, and edits keep the parts Homer doesn't model
from homer import cli  # noqa: E402

blank = dict.fromkeys(cli.RULE_KEYS)
pascal = {"Id": "R1", "DisplayName": "tpc", "IsEnabled": True,
          "Conditions": {"FromAddresses": [{"EmailAddress": {"Address": "tpc@x.com"}}], "HasAttachments": True},
          "Actions": {"MoveToFolder": "F1", "StopProcessingRules": True}}
ol = outlook._recase(pascal, str.lower)
assert outlook._recase(ol, str.upper) == pascal and ol["conditions"]["fromAddresses"][0]["emailAddress"]["address"]
r = outlook._rule(ol, {"F1": "Placements"}.get)
assert (r["from"], r["move"], r["read"], r["other"]) == (["tpc@x.com"], "Placements", False, True)
assert cli.describe_rule(r) == "from: tpc@x.com -> move to Placements (+ more)"
n = outlook._native({**blank, "from": ["cell@x.com"], "read": True}, ol)
assert n["conditions"] == {"senderContains": ["cell@x.com"], "hasAttachments": True}  # address form replaced, rest kept
assert n["actions"] == {"moveToFolder": "F1", "stopProcessingRules": True, "markAsRead": True}
assert ol["conditions"]["fromAddresses"]  # base left untouched
n = outlook._native({**blank, "archive": True, "forward": ["a@x.com"]}, folder_id=lambda f: "id-" + f)
assert n["actions"] == {"moveToFolder": "id-archive", "forwardTo": [{"emailAddress": {"address": "a@x.com"}}]}

gf = {"id": "G1", "criteria": {"from": "a@x.com OR b@x.com", "query": "invoice"},
      "action": {"addLabelIds": ["Label_7", "STARRED"], "removeLabelIds": ["INBOX", "UNREAD"]}}
r = gmail._rule(gf, {"Label_7": "Bills"}.get)
assert (r["from"], r["has"], r["move"], r["archive"], r["read"], r["other"]) == (
    ["a@x.com", "b@x.com"], ["invoice"], "Bills", False, True, True)  # STARRED counts as more
r = gmail._rule({"id": "G2", "criteria": {"to": "me+x@x.com"}, "action": {"removeLabelIds": ["INBOX"]}})
assert r["archive"] and not r["move"] and not r["other"]
r = gmail._rule({"id": "G3", "criteria": {"from": "bank@x.com"}, "action": {"addLabelIds": ["Label_7"]}}, {"Label_7": "Bills"}.get)
assert cli.describe_rule(r) == "from: bank@x.com -> label Bills"  # label only, mail stays in the inbox
n = gmail._native({**blank, "move": "Bills", "read": False, "subject": ["due"]}, gf, {"Bills": "Label_9"}.get)
assert n == {"criteria": {"from": "a@x.com OR b@x.com", "query": "invoice", "subject": "due"},
             "action": {"addLabelIds": ["Label_9", "STARRED"], "removeLabelIds": ["INBOX"]}}  # old folder label swapped
assert gmail._native({**blank, "from": ["z@x.com"], "delete": True}) == {
    "criteria": {"from": "z@x.com"}, "action": {"addLabelIds": ["TRASH"]}}

# a lapsed Google sign-in (7 days, for apps in Testing) signs in again and carries on; one nobody finishes times out
import http.server  # noqa: E402
import io  # noqa: E402
import contextlib  # noqa: E402

gacct = {"email": "me@gmail.com", "client_id": "c", "client_secret": "s"}
real = gmail.post_form, gmail.secret_get, gmail.http_json, gmail._google_login, gmail.webbrowser.open
logins = []
gmail.post_form = lambda url, data: {"error": "invalid_grant"}
gmail.secret_get = lambda name, kind: "rt"
gmail.http_json = lambda url, tok, data=None, method=None: {"filter": [], "token": tok}
gmail._google_login = lambda name, acct: logins.append(name) or gmail._gtokens.update({name: ("fresh", time.time())})
gmail._gtokens.clear()
with contextlib.redirect_stderr(io.StringIO()) as err:
    assert gmail._api("g", gacct, "/settings/filters")["token"] == "fresh" and logins == ["g"]
assert "opening the sign-in page" in err.getvalue()
gmail.post_form, gmail.secret_get, gmail.http_json, gmail._google_login, gmail.webbrowser.open = real
gmail.webbrowser.open = lambda url: True


class QuickServer(http.server.HTTPServer):
    timeout = property(lambda self: 0.2, lambda self, v: None)  # 5 minutes is long for a test


real_server, http.server.HTTPServer = http.server.HTTPServer, QuickServer
try:
    with contextlib.redirect_stderr(io.StringIO()):
        gmail._google_login("g", gacct)
    raise AssertionError("sign-in without a browser answer should give up")
except SystemExit as e:
    assert "no answer from the browser" in str(e)
finally:
    http.server.HTTPServer, gmail.webbrowser.open = real_server, real[4]
print("rules ok")

# editing rules: an empty list, move "" and archive False take a part off; None leaves it alone
def gm(changes, add=(), rm=(), **action):
    """What's left of a filter's action after the changes."""
    base = {"criteria": {"from": "a@x.com"}, "action": {"addLabelIds": list(add), "removeLabelIds": list(rm), **action}}
    new = gmail._native({**blank, **changes}, base, lambda name: "Label_" + name)
    assert new["criteria"] == base["criteria"]
    return new["action"]


moves = dict(add=["Label_7", "STARRED"], rm=["INBOX", "UNREAD"])
assert gm({}, **moves) == {"addLabelIds": ["Label_7", "STARRED"], "removeLabelIds": ["INBOX", "UNREAD"]}
assert gm({"move": ""}, **moves) == {"addLabelIds": ["STARRED"], "removeLabelIds": ["UNREAD"]}  # back in the inbox
assert gm({"move": "", "archive": True}, **moves) == {"addLabelIds": ["STARRED"], "removeLabelIds": ["INBOX", "UNREAD"]}
assert gm({"archive": False}, **moves) == gm({}, **moves)  # it's a move, which skips the inbox too
assert gm({"move": ""}, add=["Label_9", "Label_7"], rm=["INBOX"]) == {"addLabelIds": ["Label_7"]}  # the one _rule shows
assert gm({"move": ""}, add=["Label_7"]) == {"addLabelIds": ["Label_7"]}  # only a label, never a move
assert gm({"archive": False}, rm=["INBOX", "UNREAD"]) == {"removeLabelIds": ["UNREAD"]}
assert gm({"archive": False, "move": "8"}, rm=["INBOX"]) == {"addLabelIds": ["Label_8"], "removeLabelIds": ["INBOX"]}
assert gm({"archive": False, "move": ""}, rm=["INBOX"], forward="b@x.com") == {"forward": "b@x.com"}
assert gm({"forward": []}, forward="b@x.com") == {}
assert gmail._native({**blank, "has": []}, gf)["criteria"] == {"from": "a@x.com OR b@x.com"}

assert outlook._native(blank, ol)["actions"] == ol["actions"] and outlook._native(blank, ol)["conditions"] == ol["conditions"]
n = outlook._native({**blank, "from": [], "move": "", "subject": ["due"]}, ol)  # the exact-address form goes as well
assert n["conditions"] == {"hasAttachments": True, "subjectContains": ["due"]} and n["actions"] == {"stopProcessingRules": True}
fw = {"conditions": {"senderContains": ["a"], "subjectContains": ["b"]},
      "actions": {"moveToFolder": "F1", "forwardTo": [{"emailAddress": {"address": "b@x.com"}}]}}
n = outlook._native({**blank, "subject": [], "forward": []}, fw)
assert n["conditions"] == {"senderContains": ["a"]} and n["actions"] == {"moveToFolder": "F1"}
assert outlook._native({**blank, "move": "", "archive": True}, fw, lambda f: f)["actions"]["moveToFolder"] == "archive"
assert outlook._native({**blank, "has": ["x"]}, {"conditions": None})["conditions"] == {"bodyOrSubjectContains": ["x"]}

# rules tokens are replaced after 45 minutes; a lapsed sign-in opens no browser where nobody would see it (the TUI)
real = (gmail.post_form, gmail.secret_get, gmail.http_json, gmail._google_login, outlook._token, outlook.http_json)
asked = []
gmail.post_form = lambda url, data: asked.append("g") or {"access_token": f"t{len(asked)}"}
gmail.secret_get = lambda name, kind: "rt"
gmail.http_json = outlook.http_json = lambda url, tok, data=None, method=None: tok
outlook._token = lambda name, acct, scope: asked.append("o") or (f"t{len(asked)}", None)
gmail._gtokens.clear()
outlook._rules_apis.clear()
try:
    for call, kept in ((lambda: gmail._api("g", gacct, "/labels"), gmail._gtokens),
                       (lambda: outlook._rules_call("g", {}), outlook._rules_apis)):
        asked.clear()
        assert [call(), call()] == ["t1", "t1"]
        kept["g"] = *kept["g"][:-1], time.time() - 44 * 60
        assert call() == "t1"
        kept["g"] = *kept["g"][:-1], time.time() - 46 * 60
        assert [call(), call()] == ["t2", "t2"] and len(asked) == 2
    gmail.post_form = lambda url, data: {"error": "invalid_grant"}
    gmail._google_login = lambda name, acct: asked.append("browser")
    gmail._gtokens.clear()
    gmail.BROWSER = False
    try:
        gmail._api("g", gacct, "/labels")
        raise AssertionError("a lapsed sign-in should stop here")
    except SystemExit as e:
        assert str(e).splitlines()[1] == "run: homer login -a g --rules" and "browser" not in asked
finally:
    gmail.BROWSER = True
    gmail.post_form, gmail.secret_get, gmail.http_json, gmail._google_login, outlook._token, outlook.http_json = real
    gmail._gtokens.clear()
    outlook._rules_apis.clear()
print("rules editing ok")

# S5: the CLI prints mail without terminal control characters, keeping newlines and tabs
assert cli.plain("a\x1b[31mb\r\x9bc\x07\n\td") == "a[31mbc\n\td"
# OpenPGP: a signed mail survives being written out for SMTP or IMAP, and any change to it shows up
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

if shutil.which("gpg"):
    with tempfile.TemporaryDirectory() as tmp:
        os_env = dict(os.environ)
        os.environ["GNUPGHOME"] = tmp
        try:
            subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-gen-key", "T <t@example.com>", "ed25519",
                            "sign", "never"], check=True, capture_output=True)
            att = Path(tmp) / "notes.pdf"
            att.write_bytes(b"%PDF fake\xff")
            acct = {"email": "t@example.com"}
            plain = homer.build_message(acct, ["x@example.com"], [], [], "Héllo", "wörld, ünïcode\n", [att])
            signed = homer.sign(acct, plain)
            for pol in (email.policy.SMTP, email.policy.default):  # smtplib and Graph use CRLF, IMAP APPEND here LF
                raw = signed.as_bytes(policy=pol)
                back = email.message_from_bytes(raw, policy=email.policy.default)
                assert homer.signature(raw).startswith("good signature from T <t@example.com>"), homer.signature(raw)
                assert homer.body_text(back).strip() == "wörld, ünïcode" and back["Subject"] == "Héllo"
                assert [p.get_filename() for p in homer.attachments(back)] == ["notes.pdf"]  # no signature.asc
            raw = signed.as_bytes(policy=email.policy.SMTP)
            assert homer.signature(raw.replace(b"=C3=B6", b"=C3=A4", 1)).startswith("BAD")
            assert homer.signature(plain.as_bytes()) is None
            try:
                homer.sign({"email": "nobody@example.com"}, plain)
                raise AssertionError("signed without a key")
            except SystemExit as e:
                assert "gpg --quick-gen-key" in str(e)
        finally:
            subprocess.run(["gpgconf", "--kill", "gpg-agent"], capture_output=True)
            os.environ.clear()
            os.environ.update(os_env)
    print("signing ok")
else:
    print("signing skipped: no gpg")

# the background helper: a command runs as `homer` would, over a real socket, and a code change makes it step aside
import os  # noqa: E402
import sys  # noqa: E402
from homer import daemon  # noqa: E402


def fake_run(a):
    print(sys.stdin.read() if not sys.stdin.isatty() else "tty", os.getcwd())
    if a.cmd == "mark":
        homer.die("nope")


real_run, real_mtime, cwd = cli.run, daemon._code_mtime, os.getcwd()
cli.run = fake_run
with tempfile.TemporaryDirectory() as tmp:
    assert daemon.handle({"argv": ["send", "--to", "x@x.com", "-s", "hi"], "cwd": tmp, "stdin": "body"}) == {
        "code": 0, "out": f"body {tmp}\n", "err": ""}  # piped stdin and the caller's directory
    assert daemon.handle({"argv": ["mark", "read", "1"], "cwd": "/", "stdin": None}) == {
        "code": 1, "out": "tty /\n", "err": "homer: nope\n"}  # die() is exit 1 with its message
    assert os.getcwd() == cwd
    daemon.SOCK = Path(tmp) / "homer.sock"
    t = threading.Thread(target=daemon.serve, args=(False,), daemon=True)  # no sync round against real accounts
    t.start()
    while not daemon.SOCK.exists():
        time.sleep(0.01)
    assert daemon.call({"argv": ["list"], "cwd": "/", "stdin": None}) == {"code": 0, "out": "tty /\n", "err": ""}
    daemon._code_mtime = lambda: real_mtime() + 1  # homer was updated
    assert daemon.call({"argv": ["list"], "cwd": "/", "stdin": None}) is None and not daemon.SOCK.exists()
    t.join(5)
    assert not t.is_alive() and daemon.call({"stop": True}) is None  # gone, and nothing listening
cli.run, daemon._code_mtime = real_run, real_mtime

# a sync round of the background service: listings saved for the TUI, and a notification only for new unread
# mail from someone else in a folder picked with N (Mailbox unless you pick), never on the first round
with tempfile.TemporaryDirectory() as tmp:
    store.CACHE, store.FOLDERS_FILE, store.STATE_FILE = Path(tmp) / "c", Path(tmp) / "f.toml", Path(tmp) / "t.toml"
    inbox = [row(1, "INBOX", "a@x.com", "t1", "2026-10-11T10:00:00+00:00", unread=True)]
    fakes = types.SimpleNamespace(
        special_folders=lambda n, a: {r"\Inbox": "INBOX", r"\All": "All", r"\Trash": "Trash"},
        summaries=lambda n, a, f, k, q=None: [dict(m) for m in inbox] if f == "INBOX" else [])
    real = homer.load_config, cli.BACKENDS, daemon.notify
    homer.load_config, cli.BACKENDS = lambda: {"accounts": {"g": {"email": "me@x.com"}}}, {"gmail": fakes}
    said = []
    daemon.notify = lambda title, body: said.append((title, body))
    daemon.sync_once()
    acct = store.Account("g", {"email": "me@x.com"}, fakes, {})
    assert [m["id"] for m in acct.cached("Mailbox")] == ["1"] and acct.fresh("Mailbox") and said == []
    inbox[:0] = [row(2, "INBOX", "b@x.com", "t2", "2026-10-11T11:00:00+00:00", unread=True),
                 row(3, "INBOX", "me@x.com", "t3", "2026-10-11T12:00:00+00:00", unread=True)]
    daemon.sync_once()
    assert len(said) == 1 and said[0][0] == "homer · g · Mailbox" and said[0][1].endswith("  b@x.com: st2"), said
    store.save_state({"notify": {"g": ["Archive"]}})
    assert store.load_state() == {"notify": {"g": ["Archive"]}}
    inbox.insert(0, row(4, "INBOX", "c@x.com", "t4", "2026-10-11T13:00:00+00:00", unread=True))
    daemon.sync_once()
    assert len(said) == 1 and len(acct.cached("Mailbox")) == 4  # saved, but Mailbox is no longer announced
    assert not list(acct.dir.glob("*.tmp"))

    # what counts as new, with a full listing (PAGE mails) and older unread mail below it
    when = lambda i: (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i)).isoformat()
    mail = lambda i, **kw: row(i, "INBOX", "a@x.com", f"t{i}", when(i), unread=True, **kw)
    fakes.summaries = lambda n, a, f, k, q=None: [dict(m) for m in inbox[:k]] if f == "INBOX" else []
    store.save_state({"notify": {"g": ["Mailbox"]}})
    inbox[:] = [mail(i) for i in range(100, 30, -1)]

    def news():
        said.clear()
        daemon.sync_once()
        return [(t, [line.split("  ", 1)[-1] for line in body.split("\n")]) for t, body in said]

    assert news() == []  # Mailbox was off, so turning it on announces nothing that came in meanwhile
    top = inbox.pop(0)
    assert news() == []  # archiving a mail lets an older one into the listing: not new
    inbox.insert(0, top)
    assert news() == []  # nor is one that comes back (undo)
    del inbox[:50]
    assert news() == []  # nor the next page, after the whole listing was archived
    inbox.insert(0, mail(101))
    acct.store("Mailbox", acct.fetch("Mailbox", store.PAGE))
    assert news() == [("homer · g · Mailbox", ["a@x.com: st101"])]  # new, though the TUI synced it first
    inbox[:0] = [mail(i) for i in range(108, 101, -1)]
    assert news() == [("homer · g · 7 new in Mailbox", [f"a@x.com: st{i}" for i in range(108, 103, -1)] + ["and 2 more"])]
    inbox[:] = [{**mail(109), "when": datetime.now(timezone.utc).isoformat()}]
    assert news() == [("homer · g · Mailbox", ["a@x.com: st109"])]  # new mail in a folder you just emptied
    assert news() == []

    # accounts sync at the same time: each waits here for the other
    both = threading.Barrier(2, timeout=5)
    fakes.special_folders = lambda n, a: both.wait() >= 0 and {r"\Inbox": "INBOX"}
    homer.load_config = lambda: {"accounts": {n: {"email": f"{n}@x.com"} for n in ("p", "q")}}
    daemon.sync_once()
    assert all(store.Account(n, {"email": "x"}, fakes, {}).fresh("Mailbox") for n in ("p", "q"))
    homer.load_config, cli.BACKENDS, daemon.notify = real

# notify-send reads the body as markup and expands backslashes, and a subject can hold anything
ran, real_run = [], subprocess.run
subprocess.run = lambda args, **kw: ran.append(args)
daemon.notify("t", "C:\\new <b>&")
subprocess.run = real_run
assert ran[0][-2:] == ["t", "C:\\\\new &lt;b&gt;&amp;"], ran
print("daemon ok")

# the TUI itself, driven headless against a fake backend: archive + undo, then send a mail
try:
    from homer import tui
except ModuleNotFoundError:
    print("tui skipped: Textual not installed")
else:
    with tempfile.TemporaryDirectory() as tmp:
        store.CACHE, store.FOLDERS_FILE = Path(tmp) / "cache", Path(tmp) / "folders.toml"
        tui.base.DRAFTS, tui.base.SEND_DELAY = Path(tmp) / "drafts", 2  # the countdown's first tick can come at once, so 1 could send before the check

        # S2: `v` pages block scripts and remote loads, after the doctype so the page keeps standards mode
        tui.base.VIEW, opened, real_open = Path(tmp) / "view", [], tui.base.open_external
        tui.base.open_external = opened.append
        html = email.message.EmailMessage()
        html.set_content("<!DOCTYPE html><p>hi<img src='https://t.example/pixel'></p>", subtype="html")
        tui.base.open_in_browser(html)
        tui.base.open_external = real_open
        assert opened[0].read_text().startswith("<!DOCTYPE html>" + tui.base.CSP)

        # S4: what was opened over a day ago is deleted, what was opened just now stays
        old = tui.base.VIEW / "old.pdf"
        old.write_bytes(b"x")
        os.utime(old, (time.time() - 90000,) * 2)
        tui.base.clean_view()
        assert list(tui.base.VIEW.iterdir()) == [opened[0]]
        box = {"INBOX": [row(1, "INBOX", "a@x.com", "t1", "2026-10-11T10:00:00+00:00", unread=True)],
               "Sent": [], "All": [], "Trash": []}
        done = []

        def move(n, a, folder, refs, dest):
            done.append((folder, dest))
            box[dest] += [{**m, "folder": dest, "id": m["id"] + "0"} for m in box[folder] if m["id"] in refs]
            box[folder] = [m for m in box[folder] if m["id"] not in refs]
            return [r + "0" for r in refs]

        fake = types.SimpleNamespace(
            special_folders=lambda n, a: {r"\Inbox": "INBOX", r"\Sent": "Sent", r"\All": "All", r"\Trash": "Trash"},
            summaries=lambda n, a, f, k, q=None: [dict(m) for m in box[f]], move=move, mark=lambda *a: None,
            fetch_raw=lambda n, a, f, ref: orig.as_bytes(), send=lambda n, a, msg, rcpts: done.append(msg))
        tui.app.BACKENDS = {"gmail": fake}

        async def drive():
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            async with app.run_test(size=(110, 30)) as pilot:
                await pilot.pause(0.5)
                await pilot.press("e")
                await pilot.pause(0.3)
                assert app.screen.convs == [] and done == [("INBOX", "All")]
                await pilot.press("u")
                await pilot.pause(0.5)
                assert done[-1] == ("All", "INBOX") and len(app.screen.convs) == 1
                await pilot.press("c")
                await pilot.pause(0.3)
                await pilot.press(*"bob@x.com", "tab", "tab", "tab", *"Hi")
                app.screen.st["text"] = "hello"  # stands in for $EDITOR
                await pilot.press("ctrl+s")
                await pilot.pause(0.3)
                assert isinstance(app.screen, tui.MainScreen), str(app.screen.query_one(tui.Status).render())
                assert app.screen.convs[0]["out"]["state"] == "wait"
                await pilot.pause(3)
                sent = done[-1]
                assert sent["To"] == "bob@x.com" and sent["Subject"] == "Hi"
                assert sent.get_body(("plain",)).get_content().rstrip().endswith(store.FOOTER_TEXT)
                assert str(app.screen.query_one(tui.Status).render()).startswith('✓ Sent "Hi" to bob@x.com')

        asyncio.run(drive())

        # newsletters: link targets, image placeholders and long tracking URLs go; prose and short links stay
        news = ("Hi Arjun,\n[image: Logo]\n<https://t.example.com/open?id=1>\n\nRead the plan <https://t.example.com/c/9>"
                " at https://example.com/trip/plan.\nTrack it: https://click.example.com/" + "a" * 60 + "\n\n\n\nBye")
        assert tui.readable(news) == ("Hi Arjun,\n\nRead the plan at https://example.com/trip/plan.\n"
                                      "Track it: click.example.com/…\n\nBye")

        # folders: Enter unticks, s saves an empty feed; R on an account row renames only what's shown
        store.STATE_FILE = Path(tmp) / "tui.toml"
        box["Sent"] = [row(9, "Sent", "me@x.com", "t9", "2026-10-11T09:00:00+00:00")]
        fake.folders = lambda n, a: ["INBOX", "Sent", "All", "Trash", "News"]

        async def drive2():
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}},
                             "tui": {"theme": "nord", "colors": {"sent": "nonsense!!"}}}, "g")
            async with app.run_test(size=(110, 30)) as pilot:
                await pilot.pause(0.5)
                main = app.screen
                assert app.theme == "nord" and "colors.sent" in str(main.query_one(tui.Status).render())
                sent = next(c for c in main.convs if c["mine"])
                assert main.row(sent, 80).plain.startswith(" →")
                both = {**sent, "mine": False, "msgs": sent["msgs"] + [{**sent["msgs"][0], "addr": "a@x.com"}]}
                assert any(s.style == tui.STYLE["thread"] and "(2)" in main.row(both, 80).plain[s.start:s.end]
                           for s in main.row(both, 80).spans)  # you replied in it: the count is coloured
                acct = app.accounts["g"]
                acct.set_sources("Feed", ["News"])
                app.push_screen(tui.MapScreen(acct, "Feed"))
                await pilot.pause(0.5)
                app.screen.query_one(tui.Ticks).highlighted = 0
                await pilot.press("enter", "s")
                await pilot.pause(0.2)
                assert app.screen is main and store.load_maps()["g"]["Feed"] == []
                for close in ("f", "escape"):  # the pane's own keys close it
                    await pilot.press("f")
                    await pilot.pause(0.2)
                    assert main.has_class("panes")
                    await pilot.press(close)
                    await pilot.pause(0.2)
                    assert not main.has_class("panes") and main.query_one("#list").has_focus
                await pilot.press("f")
                await pilot.pause(0.2)
                main.query_one(tui.FolderPane).highlighted = 0  # the account row
                await pilot.press("R", *"\b" * 5, *"Work", "enter")
                await pilot.pause(0.2)
                assert acct.label == "Work" and store.load_state() == {"names": {"g": "Work"}} and acct.name == "g"
                assert str(main.query_one("#hleft").render()).startswith("homer · Work ·")

                # ctrl+t: the cursor previews a theme, Esc puts nord back, Enter keeps and saves one
                await pilot.press("escape", "ctrl+t", "j")
                await pilot.pause(0.2)
                assert app.theme != "nord"
                await pilot.press("escape")
                await pilot.pause(0.2)
                assert app.theme == "nord" and "theme" not in store.load_state()
                await pilot.press("ctrl+t", "k", "enter")
                await pilot.pause(0.2)
                assert app.screen is main and store.load_state() == {"theme": app.theme, "names": {"g": "Work"}}
                assert app.theme != "nord" and tui.STYLE["me"].endswith(app.get_css_variables()["accent"])

                # a role takes the next colour of the theme's palette, and follows the theme when it changes
                await pilot.press("ctrl+t", "tab", "right", "b", "enter")
                await pilot.pause(0.2)
                assert store.load_state()["colors"] == {"unread": "$secondary"}  # bold toggled off
                assert tui.STYLE["unread"] == app.get_css_variables()["secondary"]
                await pilot.press("ctrl+t", "j", "enter")
                await pilot.pause(0.2)
                assert tui.STYLE["unread"] == app.get_css_variables()["secondary"] and app.screen is main

        asyncio.run(drive2())

        # the preview follows the cursor: each row shows its own conversation, newest mail opened, even when
        # the cursor moves faster than the server answers
        mails = {}
        inbox = []
        for i, (addr, thread, hour) in enumerate([("a@x.com", "p1", 9), ("me@x.com", "p1", 10), ("b@x.com", "p2", 8),
                                                  ("me@x.com", "p3", 7), ("c@x.com", "p4", 6), ("d@x.com", "p5", 5)]):
            inbox.append(row(100 + i, "INBOX", addr, thread, f"2026-10-11T{hour:02}:00:00+00:00", to=("", "z@x.com")))
            m = email.message.EmailMessage()
            m.set_content(f"Body of mail {100 + i}")
            mails[str(100 + i)] = m

        def slow_raw(n, a, f, ref):
            time.sleep(0.15)  # a server slower than the cursor
            return mails[ref].as_bytes()

        fake3 = types.SimpleNamespace(
            special_folders=lambda n, a: {r"\Inbox": "INBOX", r"\Sent": "Sent", r"\All": "All", r"\Trash": "Trash"},
            summaries=lambda n, a, f, k, q=None: [dict(m) for m in inbox] if f == "INBOX" else [],
            fetch_raw=slow_raw, mark=lambda *a: None)

        async def drive3():
            tui.app.BACKENDS = {"gmail": fake3}
            store.CACHE = Path(tmp) / "cache3"
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            async with app.run_test(size=(140, 30)) as pilot:
                await pilot.pause(0.6)
                main = app.screen
                shown = lambda: "".join(str(w.render()) for w in main.query_one("#preview").children)

                async def check(i):
                    await pilot.pause(0.6)
                    c = main.convs[main.query_one("#list").highlighted]
                    assert c is main.convs[i] and c["subject"] in shown(), (i, shown())
                    assert f"Body of mail {c['msgs'][-1]['id']}" in shown(), (i, shown())
                    others = [m["id"] for d in main.convs if d is not c for m in d["msgs"]]
                    assert not any(f"Body of mail {o}" in shown() for o in others), (i, shown())

                assert [c["key"] for c in main.convs] == ["p1", "p2", "p3", "p4", "p5"]
                await check(0)
                for i in range(1, 5):
                    await pilot.press("j")
                    await check(i)
                for i in (3, 2):
                    await pilot.press("k")
                    await check(i)
                await pilot.press("g")
                await check(0)
                await pilot.press("G")
                await check(4)
                main.raws.clear()  # nothing cached: every row has to be fetched again
                await pilot.press("g", "j", "j", "j")  # faster than the server; only the last row may win
                await check(3)
                await pilot.press("k", "k")
                await check(1)

        asyncio.run(drive3())

        # attaching: the folder is listed under the path, any part of a name or a glob finds a file, ignoring
        # case; Tab opens a folder, ctrl+space marks files and Enter attaches the marked ones
        ents = [("2026-Report-final.pdf", False), ("report.txt", False), ("Reports", True), (".hidden", False)]
        assert tui.modals.path_matches(ents, "rep") == [ents[1], ents[2], ents[0]]
        assert tui.modals.path_matches(ents, "REPORT*") == [ents[1], ents[2]]
        assert tui.modals.path_matches(ents, "") == ents[:3] and tui.modals.path_matches(ents, ".h") == [ents[3]]
        files = Path(tmp) / "files"
        (files / "Sub").mkdir(parents=True)
        for n in ("filename-that-is-long.pdf", "other.txt", "Sub/inner.txt"):
            (files / n).write_text("x")

        async def drive4():
            tui.app.BACKENDS = {"gmail": fake3}
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            async with app.run_test(size=(140, 30)) as pilot:
                await pilot.pause(0.3)
                await pilot.press("c", "escape", "a")
                await pilot.pause(0.2)
                pick = app.screen
                pick.query_one("#path").value = f"{files}/filen*"
                await pilot.pause(0.1)
                assert [os.path.basename(p) for p, _ in pick.shown] == ["filename-that-is-long.pdf"]
                await pilot.press("enter")
                await pilot.pause(0.1)
                compose = app.screen
                assert compose.st["attach"] == [str(files / "filename-that-is-long.pdf")]
                assert app.attach_dir == f"{files}/"
                await pilot.press("a")
                await pilot.pause(0.2)
                pick = app.screen
                assert pick.query_one("#path").value == f"{files}/" and len(pick.shown) == 3
                await pilot.press(*"SU", "tab")  # a folder: Tab goes into it
                await pilot.pause(0.1)
                assert pick.query_one("#path").value == f"{files}/Sub/" and len(pick.shown) == 1
                await pilot.press("backspace", *"/../OTH", "ctrl+space")
                await pilot.pause(0.1)
                assert "1 marked" in str(pick.query_one("#hint").render())
                assert [Path(p).name for p in pick.marked] == ["other.txt"], (pick.marked, pick.query_one("#path").value)
                await pilot.press(*["backspace"] * 3, "ctrl+space", "enter")  # the first row now: filename…
                await pilot.pause(0.1)
                assert [Path(p).name for p in compose.st["attach"]] == [
                    "filename-that-is-long.pdf", "other.txt", "filename-that-is-long.pdf"]
                await pilot.press("a")
                await pilot.pause(0.2)
                app.screen.query_one("#path").value = "/no/such/folder/x"
                await pilot.pause(0.1)
                assert "Can't read" in str(app.screen.query_one("#hint").render())
                app.screen.query_one("#path").value = f"{files}/zzz"
                await pilot.pause(0.1)
                assert 'No match for "zzz"' in str(app.screen.query_one("#hint").render())

        asyncio.run(drive4())

        # Archive fed by two server folders: e asks which, and offers the last one picked first next time
        store.save_maps({"g": {"Archive": ["All", "Old"]}})
        box.update(INBOX=[row(1, "INBOX", "a@x.com", "t1", "2026-10-11T10:00:00+00:00"),
                          row(2, "INBOX", "b@x.com", "t2", "2026-10-11T11:00:00+00:00")], Old=[], Sent=[])

        async def drive5():
            tui.app.BACKENDS = {"gmail": fake}
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            async with app.run_test(size=(110, 30)) as pilot:
                await pilot.pause(0.5)
                await pilot.press("e")
                await pilot.pause(0.2)
                assert isinstance(app.screen, tui.modals.MovePicker) and app.screen.choices == ["All", "Old"]
                await pilot.press(*"old", "enter")
                await pilot.pause(0.3)
                assert done[-1] == ("INBOX", "Old") and len(app.screen.convs) == 1, (done[-1], app.screen.convs)
                await pilot.press("e")
                await pilot.pause(0.2)
                assert app.screen.choices == ["Old", "All"]
                await pilot.press("escape")
                await pilot.pause(0.2)
                assert done[-1] == ("INBOX", "Old") and len(app.screen.convs) == 1  # Esc moved nothing
                store.save_maps({})
                app.screen.acct.maps = {}
                await pilot.press("e")
                await pilot.pause(0.3)
                assert done[-1] == ("INBOX", "All")  # one source: straight there

        asyncio.run(drive5())

        # with the background service running and a listing it saved just now, the TUI opens without syncing,
        # takes newer listings as the service saves them, and mail moved away here doesn't come back from one
        asked = []
        served = [row(1, "INBOX", "a@x.com", "t1", "2026-10-11T10:00:00+00:00"),
                  row(2, "INBOX", "b@x.com", "t2", "2026-10-11T11:00:00+00:00")]
        fake6 = types.SimpleNamespace(**{**vars(fake), "summaries": lambda *a, **k: asked.append(a) or []})
        store.Account("g", {"email": "me@x.com"}, fake6, {}).store("Mailbox", served)
        real_running = daemon.running
        daemon.running = lambda: True

        async def drive6():
            tui.app.BACKENDS = {"gmail": fake6}
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            async with app.run_test(size=(110, 30)) as pilot:
                await pilot.pause(0.5)
                main = app.screen
                assert asked == [] and [c["key"] for c in main.convs] == ["t2", "t1"] and main.synced_at
                await pilot.press("e")  # t2 into All, the one Archive source
                await pilot.pause(0.3)
                time.sleep(0.01)
                store.Account("g", {"email": "me@x.com"}, fake6, {}).store(  # saved by the service before the move
                    "Mailbox", served + [row(5, "INBOX", "c@x.com", "t5", "2026-10-11T12:00:00+00:00", unread=True)])
                await pilot.pause(1.3)
                assert [c["key"] for c in main.convs] == ["t5", "t1"] and asked == []
                assert "1 new in Mailbox" in str(main.query_one(tui.Status).render())

        asyncio.run(drive6())

        # O opens an attachment from a copy in VIEW, from the list (any mail of the conversation) and the reader:
        # one straight away, several through a box that picks by position, as two can share a name
        def with_files(*files, logo=False):
            m = email.message.EmailMessage()
            m.set_content("see attached")
            if logo:
                m.add_attachment(b"png", maintype="image", subtype="png", filename="logo.png", disposition="inline",
                                 cid="<logo@x>")
            for name, data in files:
                m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
            return m

        amails = {"1": with_files(("plan.pdf", b"plan"), logo=True), "2": with_files(),  # t1: the older one has it
                  "3": with_files(("[v2] notes.txt", b"first"), ("[v2] notes.txt", b"second")),
                  "4": with_files(logo=True)}
        abox = [row(i, "INBOX", "a@x.com", t, f"2026-10-11T{h}:00:00+00:00")
                for i, t, h in ((1, "t1", 10), (2, "t1", 13), (3, "t2", 12), (4, "t3", 11))]
        gate = threading.Event()  # shut, the server doesn't answer
        gate.set()
        fake_a = types.SimpleNamespace(**{
            **vars(fake), "summaries": lambda n, a, f, k, q=None: [dict(m) for m in abox] if f == "INBOX" else [],
            "fetch_raw": lambda n, a, f, ref: gate.wait(10) and amails[ref].as_bytes()})

        async def drive_attach():
            tui.app.BACKENDS = {"gmail": fake_a}
            store.CACHE = Path(tmp) / "cache_attach"
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            async with app.run_test(size=(140, 30)) as pilot:
                await pilot.pause(0.6)
                main = app.screen
                status = lambda: str(app.screen.query_one(tui.Status).render())
                got = lambda: [p.read_bytes() for p in opened]

                async def press(*keys):
                    await pilot.press(*keys)
                    await pilot.pause(0.4)

                assert [c["key"] for c in main.convs] == ["t1", "t2", "t3"]
                await press("O")
                assert got() == [b"plan"] and status() == "Opened plan.pdf" and app.screen is main, (opened, status())
                assert opened[0].parent == tui.base.VIEW

                await press("j", "O")
                assert isinstance(app.screen, tui.modals.AttachPicker) and len(opened) == 1
                lst = app.screen.query_one("#parts")
                assert [str(o.prompt) for o in lst.options] == ["[v2] notes.txt  ·  5 B", "[v2] notes.txt  ·  6 B"]
                await press("a", "down", "enter")  # a ticks all when saving; here it does nothing
                assert got()[1:] == [b"second"] and status() == "Opened [v2] notes.txt" and app.screen is main
                await press("O", "escape")
                assert len(opened) == 2 and app.screen is main

                await press("enter", "O")  # the same from the open conversation
                reader = app.screen_stack[-2]
                await press("enter")
                assert got()[2:] == [b"first"] and app.screen is reader and status() == "Opened [v2] notes.txt"
                await press("s", "down", "O")  # s still saves, with O to look first, and stays open
                assert got()[3:] == [b"second"] and app.screen.query_one(tui.modals.SelectionList)
                assert not list(saves.iterdir())
                await press("enter")
                assert app.screen is reader and [f.read_bytes() for f in saves.iterdir()] == [b"second"]
                await press("q", "j", "O")  # an inline image is not an attachment
                assert len(opened) == 4 and status() == "No attachments"
                await press("enter", "O")
                assert len(opened) == 4 and status() == "No attachments" and app.screen is not main
                await press("q", "g", "enter", "p", "enter", "O")  # the older mail, expanded
                assert got()[4:] == [b"plan"] and status() == "Opened plan.pdf"
                await press("q")

                for leave, back in (("j", "k"), ("f", "enter"), ("question_mark", "escape")):
                    gate.clear()
                    main.raws.clear()
                    await press("O", leave)  # gone to another row, pane or window before the mails arrive
                    gate.set()
                    await pilot.pause(0.6)
                    assert len(opened) == 5, leave
                    await press(back)
                assert app.screen is main

                main.outbox.append({"id": "o1", "acct": main.acct, "msg": orig, "state": "failed",
                                    "st": {"attach": ["x"], "text": ""}})
                main.rebuild()
                await press("g", "O")  # mail still in the outbox has nothing on the server to open
                assert len(opened) == 5 and status() == "Nothing to open yet" and app.screen is main, status()

        saves, opened = Path(tmp) / "downloads", []
        saves.mkdir()
        holders = [m for m in (tui.base, tui.modals, tui.reader) if hasattr(m, "DOWNLOADS")]
        real = tui.base.VIEW, tui.base.open_external, tui.base.DOWNLOADS
        tui.base.VIEW, tui.base.open_external = Path(tmp) / "view_attach", opened.append
        for m in holders:
            m.DOWNLOADS = saves
        try:
            asyncio.run(drive_attach())
        finally:
            tui.base.VIEW, tui.base.open_external = real[:2]
            for m in holders:
                m.DOWNLOADS = real[2]
        daemon.running = real_running

        # the kitty window: synthwave's page and glass cards are made see-through in exactly the colours Textual
        # paints them, and a theme without images clears the image and the list again
        from homer.tui import kitty

        async def drive7():
            app = tui.Homer({"accounts": {}}, None)
            async with app.run_test(size=(140, 30)) as pilot:
                await pilot.pause(0.3)
                app.paint_roles("synthwave")
                app.action_pick_theme()
                await pilot.pause(0.6)
                v = app.get_css_variables()
                opts = dict(o.split("=", 1) for o in kitty.look("synthwave", "sunset", v))
                assert opts["font_family"] == "Space Mono" and Path(opts["background_image"]).is_file()
                clear = dict(c.split("@") for c in opts["transparent_background_colors"].split())
                card = app.screen.query_one("#sampleconv .mail")
                assert card.background_colors[1].hex in clear and app.screen.styles.background.hex in clear, clear
                themes = app.screen.query_one("#themes")
                assert themes.has_focus and themes.background_colors[1].hex in clear  # focus tints it
                assert app.screen.query_one("#backbox").display  # synthwave has images to pick from
                opts = dict(o.split("=", 1) for o in kitty.look("nord", None, v))
                assert opts["background_image"] == "none" and opts["transparent_background_colors"] == ""

        asyncio.run(drive7())

        # rules: L in the folder pane lists the account's; the form sends only what changed, and stays until it's saved
        empty = {**blank, **{k: [] for k in ("from", "to", "subject", "has", "label", "forward")}, "enabled": True,
                 "archive": False, "read": False, "delete": False, "other": False, "name": ""}
        rules = {"g": [{**empty, "id": "G1", "from": ["bank@x.com"], "move": "Bills", "read": True},
                       {**empty, "id": "G2", "subject": ["Sale, [today] only"], "label": ["News"]},
                       {**empty, "id": "G3", "read": True, "other": True}],  # only conditions homer doesn't show
                 "inst": [{**empty, "id": "O1", "name": "Dean", "enabled": False, "from": ["dean@x.com"],
                           "move": "Deep folder"}]}
        sent, fail, gate = [], {}, threading.Event()
        gate.set()

        def served(fn):
            def call(n, a, *args):
                gate.wait(5)
                if fn in fail:
                    raise SystemExit(fail[fn])
                if fn == "rules_list":
                    return [dict(r) for r in rules[n]]
                sent.append((fn, *args))
                if fn == "rm_rule":
                    rules[n] = [r for r in rules[n] if r["id"] != args[0]]
            return call
        ruled = types.SimpleNamespace(**{
            **vars(fake), "folders": lambda n, a: ["INBOX", "Bills", "R&-D", "Caf&AOk-", "[Gmail]/All Mail"],
            **{fn: served(fn) for fn in ("rules_list", "add_rule", "edit_rule", "rm_rule")}})

        async def drive_rules():
            tui.app.BACKENDS = {"gmail": ruled, "outlook": ruled}
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"},
                                          "inst": {"email": "me@i.com", "provider": "outlook"}}}, "g")
            async with app.run_test(size=(110, 30)) as pilot:
                async def press(*keys):
                    await pilot.press(*keys)
                    await pilot.pause(0.3)

                def shown():
                    return "\n".join(s.text.rstrip() for s in app.screen._compositor.render_strips())

                def status():
                    return str(app.screen.query_one(tui.Status).render())

                def field(k):
                    return app.screen.query_one(f"#{k}")

                await pilot.pause(0.5)
                await press("f", "L")  # on a folder of g
                assert isinstance(app.screen, tui.RulesScreen) and app.screen.acct.name == "g"
                assert re.search(r"\n Goes to +Senders\n+ Bills +bank@x.com\n mark read\n", shown()), shown()
                assert re.search(r"\n News +subject: Sale, \[today\] only\n label only\n", shown()), shown()
                assert re.search(r"\n mark read +all mail\n \+ other settings\n", shown()), shown()
                await press("enter")
                assert isinstance(app.screen, tui.RuleScreen) and field("from").value == "bank@x.com"
                assert [n for _, n in field("move")._options][1:] == ["Bills", "R&D", "Café"]  # labels of yours, decoded
                assert not app.screen.query("#name")
                await press("ctrl+s")
                assert status().startswith("Nothing changed") and sent == []
                await press("end", *" OR card@x.com", "ctrl+s")  # only From goes, and the list comes back
                assert sent.pop() == ("edit_rule", "G1", {**blank, "from": ["bank@x.com", "card@x.com"]})
                assert isinstance(app.screen, tui.RulesScreen) and not sent

                await press("enter", "ctrl+u", "ctrl+s")  # the last condition can't go
                assert "would apply to all mail" in status() and sent == []
                await press(*"bank@x.com")
                field("read").value = False
                field("move").clear()
                await press("ctrl+s")
                assert "Say what happens" in status() and sent == []
                field("archive").value = True
                fail["edit_rule"] = "homer: server 500: no\nrun: something"
                await press("ctrl+s")
                assert status() == "! server 500: no\nrun: something" and "run: something" in shown()
                assert field("from").value == "bank@x.com" and field("archive").value
                fail.clear()
                await press("ctrl+s")
                assert sent.pop() == ("edit_rule", "G1", {**blank, "move": "", "archive": True, "read": False})

                await press("j", "enter")  # a label alone counts as an action
                assert field("subject").value == "Sale, [today] only"
                field("subject").value = "Sale, today OR Offer, now"
                await press("ctrl+s")
                assert sent.pop() == ("edit_rule", "G2", {**blank, "subject": ["Sale, today", "Offer, now"]})
                await press("j", "enter")  # never had conditions homer shows, so the rest can still change
                field("delete").value = True
                await press("ctrl+s")
                assert sent.pop() == ("edit_rule", "G3", {**blank, "delete": True})

                await press("n", "ctrl+s")
                assert "would apply to all mail" in status()
                await press(*"a@x.com", "ctrl+s")
                assert "Say what happens" in status()
                for value, problem in (("b@x.com c@x.com", "look like an address"), ("b@", "look like an address"),
                                       ("b@x.com, c@x.com", "one address only")):
                    field("forward").value = value
                    await press("ctrl+s")
                    assert problem in status() and sent == [], (value, status())
                field("forward").value = "b@x.com,"
                gate.clear()
                await press("ctrl+s", "ctrl+s", "escape")  # still on its way: no second rule, and no leaving
                assert isinstance(app.screen, tui.RuleScreen) and status() == "Saving…"
                await press("ctrl+t")  # the theme window is over the form when the server answers
                gate.set()
                await pilot.pause(0.5)
                await press("escape")
                await pilot.pause(0.3)
                assert sent == [("add_rule", {**blank, "from": ["a@x.com"], "forward": ["b@x.com"]})]
                assert isinstance(app.screen, tui.RulesScreen)
                sent.clear()

                await press("g", "D")
                assert "Delete this rule?" in shown() and "from: bank@x.com" in shown()
                await press("escape")
                assert sent == [] and len(app.screen.rules) == 3
                fail["rm_rule"] = "homer: server 500"
                await press("D", "y")
                assert status() == "! server 500" and len(app.screen.rules) == 3
                fail.clear()
                await press("D", "y")
                assert sent.pop() == ("rm_rule", "G1") and [r["id"] for r in app.screen.rules] == ["G2", "G3"]
                await press("question_mark")
                assert "read them from the server again" in shown()
                await press("escape")

                fail["rules_list"] = "homer: Google ended it\nrun: homer login -a g --rules"
                await press("ctrl+r")
                assert "Google ended it\n run: homer login -a g --rules" in shown() and app.screen.rules == []
                fail.clear()
                rules["g"].clear()
                await press("ctrl+r")
                assert "No rules yet" in shown()
                gate.clear()
                await press("ctrl+r", "escape")  # closed while loading
                gate.set()
                await pilot.pause(0.3)
                assert isinstance(app.screen, tui.MainScreen)

                await press("j", "j", "j", "j", "L")  # past Archive and Trash: inst, a closed account
                assert app.screen.acct.name == "inst", app.screen.acct.name
                assert re.search(r"\n Deep folder +dean@x.com\n “Dean”\n off\n", shown()), shown()
                await press("enter")
                assert field("name").value == "Dean" and not app.screen.query("#archive")
                assert field("move").value == "Deep folder"  # not in the listing, kept anyway
                field("name").value = " "
                await press("ctrl+s")
                assert "needs a name" in status()
                field("name").value = "The dean"
                field("forward").value = "b@x.com, c@x.com"
                await press("ctrl+s")
                assert sent.pop() == ("edit_rule", "O1", {**blank, "name": "The dean", "forward": ["b@x.com", "c@x.com"]})
                await press("enter")
                field("move").value = "Bills"
                await press("escape")  # cancel sends nothing
                assert sent == [] and isinstance(app.screen, tui.RulesScreen)
                many = [f"N{i}@X.COM" for i in range(40)]  # long rules: two lines, and all of it under the cursor
                rules["inst"] = [{**empty, "id": i, "name": "", "from": many, "move": i} for i in ("B", "A")]
                await press("ctrl+r")
                assert [r["id"] for r in app.screen.rules] == ["A", "B"]
                assert shown().count("n39@x.com") == 1 and len(re.findall(r"\+\d+ more", shown())) == 1
                first = shown().index("n39@x.com")
                await press("j")
                assert shown().count("n39@x.com") == 1 and shown().index("n39@x.com") > first
                await press("D")
                assert "n2@x.com or 37 more" in re.sub(r"\W*\n\W*", " ", shown()).lower(), shown()
                await press("escape")
                await press("escape", "j", "L")  # + new folder: the open account
                assert app.screen.acct.name == "g"

        asyncio.run(drive_rules())

        # inside the TUI a lapsed Google sign-in says what to run instead of waiting for a browser
        real_app, tui.app.Homer = tui.app.Homer, lambda cfg, name: types.SimpleNamespace(run=lambda: done.append(gmail.BROWSER))
        tui.main({}, None)
        assert done.pop() is False
        tui.app.Homer, gmail.BROWSER = real_app, True

        # templates: the account's default fills a new mail, t wraps what's written, {first} is the recipient's name
        assert store.apply_template("Hi {first},\n\n{body}\n\nRomir\n", "text\n") == ("Hi {first},\n\ntext\n\nRomir\n", 3)
        assert store.apply_template("Cheers,\nR\n", "hi") == ("Cheers,\nR\n\nhi", 4)  # no {body}: text goes after
        assert [store.first_name(t) for t in ("Kavitha Das <k@x.com>", '"Das, Kavitha" <k@x.com>', "rahul.v@x.com",
                                              "")] == ["Kavitha", "Kavitha", "Rahul", "there"]
        store.TEMPLATES = Path(tmp) / "templates"
        store.TEMPLATES.mkdir()
        (store.TEMPLATES / "formal.txt").write_text("Dear {first},\n\n{body}\n\nBest regards,\nArjun\n")
        (store.TEMPLATES / "short.txt").write_text("{body}\n\nA.\n")

        async def drive8():
            tui.app.BACKENDS = {"gmail": fake}
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com", "template": "formal"}}}, "g")
            async with app.run_test(size=(110, 30)) as pilot:
                await pilot.pause(0.5)
                await pilot.press("c")
                await pilot.pause(0.3)
                compose = app.screen
                body = compose.query_one("#body")
                assert compose.st["text"].startswith("Dear {first},") and body.cursor_location == (2, 0)
                await pilot.press(*"Kavitha Das <k@x.com>")
                compose.st["text"] = "See you Friday."
                await pilot.press("escape", "t")
                await pilot.pause(0.3)
                await pilot.press(*"short", "enter")
                await pilot.pause(0.3)
                assert compose.st["text"] == body.text == "See you Friday.\n\nA.\n"
                assert body.has_focus and body.cursor_location == (0, 15)  # on the {body} line, to go on writing
                compose.st["text"] = "Dear {first},\n\nSee you Friday.\n"
                assert compose.build().get_body(("plain",)).get_content().startswith("Dear Kavitha,")

                edits = []  # the editor, which turns the starter's sign-off into this person's

                def editor(path, line=None):
                    edits.append((path.name, line))
                    path.write_text(path.read_text().replace("Best regards,", "Thanks,\nArjun"))
                compose.edit = editor
                compose.st["text"] = "Got it."
                await pilot.press("escape", "t", *"new", "enter")  # + new template, the last row
                await pilot.pause(0.3)
                await pilot.press(*"thanks", "enter")
                await pilot.pause(0.3)
                assert edits == [("thanks.txt", 3)] and (store.TEMPLATES / "thanks.txt").exists()
                assert compose.st["text"] == "Dear {first},\n\nGot it.\n\nThanks,\nArjun\n"
                await pilot.press("escape", "t", "ctrl+e")  # edit the highlighted one, formal; then the list comes back
                await pilot.pause(0.3)
                assert edits[-1] == ("formal.txt", None) and isinstance(app.screen, tui.modals.TemplatePicker)
                await pilot.press("escape")

        asyncio.run(drive8())

        # writing: the box takes every letter while it's focused and the keys are commands only after Esc (D9), with
        # the mail you're answering beside it, or above it in a narrow window
        long = email.message_from_bytes(orig.as_bytes() + b"".join(b"line %d\r\n" % i for i in range(60)),
                                        policy=email.policy.default)
        fake9 = types.SimpleNamespace(**{
            **vars(fake), "fetch_raw": lambda *a: long.as_bytes(),
            "summaries": lambda n, a, f, k, q=None: [row(1, "INBOX", "bob@x.com", "r1", "2026-10-11T10:00:00+05:30")]
            if f == "INBOX" else []})

        async def drive_reply():
            tui.app.BACKENDS = {"gmail": fake9}
            store.CACHE = Path(tmp) / "cache9"
            app = tui.Homer({"accounts": {"g": {"email": "me@x.com"}}}, "g")
            app.suspend = contextlib.nullcontext  # a headless run has no terminal to hand over
            async with app.run_test(size=(120, 30)) as pilot:
                screen = lambda: "\n".join("".join(s.text for s in strip)
                                           for strip in app.screen._compositor.render_strips())
                status = lambda: str(app.screen.query_one(tui.Status).render())
                await pilot.pause(0.5)
                await pilot.press("r")
                await pilot.pause(0.4)
                compose = app.screen
                st, body, shown = compose.st, compose.query_one("#body"), compose.query_one("#original")
                assert "See you" in screen() and "line 3" in screen() and body.has_focus
                assert shown.region.right <= body.region.x and shown.region.y == body.region.y  # side by side
                await pilot.press(*"sDqbk", "enter", *"jX")  # commands elsewhere, letters here
                await pilot.pause(0.1)
                assert app.screen is compose and st["text"] == st["path"].read_text() == body.text == "sDqbk\njX"
                msg = compose.build()
                assert homer.body_text(msg).startswith("sDqbk\njX\n")
                assert (msg["To"], msg["Cc"], msg["Subject"]) == ("Bob <bob@x.com>", None, "Re: Plans")
                assert msg["In-Reply-To"] == "<m2@x.com>" and msg["References"] == "<m1@x.com> <m2@x.com>"

                # ctrl+down scrolls the original, not the box; j and k do the same after Esc and type nothing
                at = body.cursor_location
                await pilot.press("ctrl+down", "ctrl+down", "ctrl+down", "ctrl+up")
                await pilot.pause(0.1)
                assert shown.scroll_y == 2 and body.cursor_location == at and body.has_focus
                await pilot.press("escape", "j", "j", "k")
                await pilot.pause(0.1)
                assert shown.scroll_y == 3 and st["text"] == "sDqbk\njX" and compose.focused is None
                await pilot.press("tab", "shift+tab")  # to To (From is fixed), and back round past the original
                await pilot.pause(0.1)
                assert body.has_focus

                # a narrow window puts the original above the box, live, and leaves room to write in 24 rows
                await pilot.resize_terminal(80, 24)
                await pilot.pause(0.3)
                assert shown.region.bottom <= body.region.y and shown.region.width == 80
                assert body.region.height >= 4 and shown.region.height >= 4 and "Bob" not in body.text
                await pilot.resize_terminal(120, 30)
                await pilot.pause(0.3)
                assert shown.region.right <= body.region.x

                # ctrl+e: the same text in the editor, on the same line, and back
                real_run, ran = subprocess.run, []

                def editor(cmd, **kw):
                    ran.append(cmd)
                    path = Path(cmd[-1])
                    path.write_text(path.read_text() + "\nfrom nano")
                os_env = dict(os.environ)
                os.environ["VISUAL"] = "nano"
                subprocess.run = editor
                try:
                    await pilot.press("ctrl+e")
                    await pilot.pause(0.1)
                    assert ran == [["nano", "+2", str(st["path"])]]
                    assert st["text"] == body.text == "sDqbk\njX\nfrom nano" and status().startswith("s send")
                    # an editor that leaves no file, or one that isn't text: what you had is kept
                    subprocess.run = lambda cmd, **kw: Path(cmd[-1]).unlink()
                    await pilot.press("b")
                    await pilot.pause(0.1)
                    assert "Couldn't read" in status() and st["path"].read_text() == st["text"] == body.text
                    subprocess.run = lambda cmd, **kw: Path(cmd[-1]).write_bytes(b"caf\xe9")
                    await pilot.press("b")
                    await pilot.pause(0.1)
                    assert "UTF-8" in status() and st["path"].with_suffix(".editor").read_bytes() == b"caf\xe9"
                    assert st["path"].read_text() == st["text"] == body.text == "sDqbk\njX\nfrom nano"
                finally:
                    subprocess.run = real_run

                # an editor that isn't installed: it says so, and nothing is lost, in the templates either
                try:
                    os.environ["VISUAL"] = "no-such-editor-9"
                    await pilot.press("b")
                    await pilot.pause(0.1)
                    assert app.screen is compose and "no-such-editor-9, wasn't found" in status()
                    assert st["text"] == body.text == "sDqbk\njX\nfrom nano"
                    await pilot.press("t", "ctrl+e")
                    await pilot.pause(0.2)
                    assert app.screen is compose and "wasn't found" in status()
                    await pilot.press("t", *"new", "enter")
                    await pilot.pause(0.2)
                    await pilot.press(*"unwritten", "enter")
                    await pilot.pause(0.2)
                    assert app.screen is compose and "wasn't found" in status() and "unwritten" not in store.templates()
                finally:
                    os.environ.clear()
                    os.environ.update(os_env)

                # D after Esc discards, and undo brings the text and the original back
                await pilot.press("D")
                await pilot.pause(0.2)
                assert isinstance(app.screen, tui.MainScreen) and not st["path"].exists()
                await pilot.press("u")
                await pilot.pause(0.4)
                assert app.screen.query_one("#body").text == "sDqbk\njX\nfrom nano" and "See you" in screen()

                # ctrl+s right behind the last letters, typed while homer was busy: they're sent too
                for k in "!?":
                    app.post_message(events.Key(k, k))
                app.post_message(events.Key("ctrl+s", None))
                await pilot.pause(0.4)
                assert isinstance(app.screen, tui.MainScreen) and "!?" in homer.body_text(app.outbox[0]["msg"])
                await pilot.press("u")
                await pilot.pause(0.4)
                await pilot.press("escape", "D")
                await pilot.pause(0.2)

                # forward starts in To, with the original alongside
                await pilot.press("F")
                await pilot.pause(0.4)
                assert app.screen.query_one("#to").has_focus and "line 3" in screen()
                await pilot.press("escape", "D")
                await pilot.pause(0.2)

                # a new mail: the box has the window to itself, and Enter in Subject goes into it
                await pilot.press("c")
                await pilot.pause(0.3)
                body = app.screen.query_one("#body")
                assert not app.screen.query("#original") and body.region.width == 120
                app.screen.query_one("#subject").focus()
                await pilot.press("enter", "h", "i")
                await pilot.pause(0.1)
                assert body.has_focus and app.screen.st["text"] == "hi"
                # a theme picked over the form keeps the text
                await pilot.press("ctrl+t", "j", "enter")
                await pilot.pause(0.3)
                assert body.text == "hi"
                await pilot.press("escape", "D")
                await pilot.pause(0.2)
                assert isinstance(app.screen, tui.MainScreen)

        from textual import events
        asyncio.run(drive_reply())
        print("tui ok")
