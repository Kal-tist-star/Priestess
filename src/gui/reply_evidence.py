"""从聊天或星图查看这条记忆的来源和使用限制。"""
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                             QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)
from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices

from ..services.memory_feedback import revise_record, save_rule, source_record
from .glass_decor import apply_glass


def source_excerpt(storage, persona, owner, row):
    session = storage.load_session(row.get("session_id")) if row.get("session_id") else None
    if not session or session.persona_id != persona:
        return "这条记忆没有可定位的原始消息。"
    source_owner = (session.metadata or {}).get("contact_id") or f"owner:{persona}"
    if source_owner != (owner or f"owner:{persona}"):
        return "这个会话范围内没有可打开的原话。"
    stamp = row.get("message_time")
    indices = [i for i, m in enumerate(session.messages) if m.role == "user" and
               (m.timestamp.isoformat() == stamp if stamp else m.content[:200] == row["user_msg"])]
    if len(indices) != 1:
        return "旧记录缺少唯一的消息位置。"
    i = indices[0]
    turns = [session.messages[i]]
    for m in session.messages[i + 1:]:
        if m.role == "user":
            break
        if m.role == "assistant":
            turns.append(m)
    return session.title + "\n\n" + "\n\n".join(
        f"{m.timestamp:%Y-%m-%d %H:%M}  {'我' if m.role == 'user' else persona}\n{m.content}"
        for m in turns)


def show_records(parent, manager, persona, owner, ids, sources=(), *, recorded=True, excerpts=None, from_map=False):
    dlg = QDialog(parent)
    dlg.setWindowTitle("回复依据与记忆来源")
    dlg.setObjectName("GlassSurface")
    dlg.resize(620, 440)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(18, 16, 18, 16)
    title = "所选记忆" if from_map else "本轮提供给模型的参考资料"
    layout.addWidget(QLabel(title if recorded else "当时未记录回复依据"))
    items = QListWidget()
    items.setObjectName("GlassNav")
    layout.addWidget(items)
    rows = []
    for mid in dict.fromkeys(ids):
        row = source_record(manager.storage, persona, owner, mid)
        if row:
            rows.append(row)
            items.addItem(row["user_msg"] or row["ai_msg"])
    for url in sources:
        rows.append({"url": url})
        items.addItem(url)
    detail = QPlainTextEdit()
    detail.setObjectName("GlassInput")
    detail.setReadOnly(True)
    layout.addWidget(detail)
    actions = QHBoxLayout()
    layout.addLayout(actions)
    origin, correct, forget = [QPushButton(label) for label in
                               ("查看原话", "记错了", "以后别再用")]
    for button in (origin, correct, forget):
        button.setObjectName("GlassSecondaryBtn")
        actions.addWidget(button)

    def select(i):
        row = rows[i] if 0 <= i < len(rows) else {}
        for button in (origin, correct, forget):
            button.setEnabled("id" in row)
        url = QUrl(row.get("url", ""))
        origin.setText("打开原链接" if url.host() else "查看原话")
        if url.host() and url.scheme() in ("https", "http"):
            origin.setEnabled(True)
        text = ((excerpts or {}).get(str(row.get("id"))) or row.get("url") or
                "\n".join(filter(None, (row.get("user_msg"), row.get("ai_msg")))) or
                ("本轮没有可展示的记忆或公开资料。" if recorded else "这条回复没有保存来源记录。"))
        if "id" in row:
            rule = next((r for r in manager.storage.memory_rules(persona, owner)
                         if row["id"] in r["memory_ids"]), None)
            if rule:
                text += "\n\n" + ("已纠正：" + rule["replacement"] if rule["replacement"] else
                                    "已停用。原话保留在聊天记录里。")
        detail.setPlainText(text)

    def revise(edit):
        row = rows[items.currentRow()]
        value = ""
        if edit:
            value, ok = QInputDialog.getMultiLineText(dlg, "记错了", "正确的说法")
            if not ok or not value.strip():
                return
        elif QMessageBox.question(dlg, "以后别再用", "以后聊天跳过这条记忆，保留聊天原话？") != QMessageBox.StandardButton.Yes:
            return
        revise_record(manager.storage, persona, owner, row["id"], value)
        select(items.currentRow())

    def open_source():
        row = rows[items.currentRow()]
        if "url" in row:
            url = QUrl(row["url"])
            if url.host() and url.scheme() in ("https", "http"):
                QDesktopServices.openUrl(url)
        else:
            detail.setPlainText(source_excerpt(manager.storage, persona, owner, row))

    origin.clicked.connect(open_source)
    correct.clicked.connect(lambda: revise(True))
    forget.clicked.connect(lambda: revise(False))
    items.currentRowChanged.connect(select)
    items.setCurrentRow(0 if rows else -1)
    select(items.currentRow())
    apply_glass(dlg)
    dlg.exec()


def bubble_action(view, bubble, *, forget=False):
    manager = view.chat_manager
    session = manager.current_session
    if not session or session.id != bubble._source_session:
        return
    content = getattr(bubble, "_source_content", bubble._msg_content)
    msg = next((m for m in session.messages if m.role == bubble._msg_role and
                m.timestamp == bubble._source_time and m.content == content), None)
    owner = (session.metadata or {}).get("contact_id")
    if forget:
        if not msg:
            return
        if QMessageBox.question(view, "以后别再用", "保留这句原话，以后聊天跳过这一轮？") == QMessageBox.StandardButton.Yes:
            stamp = msg.timestamp.isoformat()
            pos = session.messages.index(msg)
            following = session.messages[pos + 1:pos + 2]
            reply = following[0].content if following and following[0].role == "assistant" else ""
            save_rule(manager.storage, session.persona_id, owner, f"turn:{session.id}:{stamp}",
                      session.id, stamp, msg.content[:200], reply[:200])
        return
    evidence = (msg.metadata or {}).get("reply_evidence") if msg else None
    show_records(view, manager, session.persona_id, owner, (evidence or {}).get("memory_ids", []),
                 (evidence or {}).get("public_sources", []), recorded=evidence is not None,
                 excerpts=(evidence or {}).get("excerpts"))
