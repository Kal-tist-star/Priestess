"""联系人 id 的路径化工具

`contacts.id` 用的是人类可读的前缀串（`owner:银狼` / `qq:12345`）—— 排障时
一眼能看出这是谁。但同一个值要当**文件名**用（每个人的关系/画像/情景记忆各
一份 json），冒号在 Windows 上非法，所以需要一个稳定的 slug 转换。

**默认值（contact_id=None）必须落到今天的文件名上**：桌面端老数据的路径是
`{persona}_relationship.json`，一个字节都不能挪 —— P1 的规矩是"老数据不迁移"。
把 None 与 `owner:<persona>` 都映射成"无后缀"就是在守这条线。
"""

_SUFFIX_UNSAFE = {":": "_", "/": "_", "\\": "_", "*": "_", "?": "_",
                  '"': "_", "<": "_", ">": "_", "|": "_"}


def is_owner_contact(contact_id: str, persona: str = "") -> bool:
    """这个 contact_id 是不是"主人本人"（含 None —— 桌面端老路径等价于主人）"""
    if not contact_id:
        return True
    if contact_id.startswith("owner:"):
        return not persona or contact_id == f"owner:{persona}"
    return False


def contact_slug(contact_id: str, persona: str = "") -> str:
    """→ 文件名后缀。主人（或 None）返回空串 = 用老文件名

    Examples:
        contact_slug(None)                    == ""
        contact_slug("owner:银狼", "银狼")     == ""
        contact_slug("qq:12345")              == "qq_12345"
        contact_slug("qq:12345", "银狼")       == "qq_12345"
    """
    if is_owner_contact(contact_id, persona):
        return ""
    slug = contact_id
    for bad, good in _SUFFIX_UNSAFE.items():
        slug = slug.replace(bad, good)
    return slug


def persona_scoped_path(base_template: str, persona: str, contact_id: str = None) -> str:
    """把 `{persona}_relationship.json` 这类模板展开成人设 × 联系人的文件名

    Args:
        base_template: 含 `{persona}` 与可选 `{suffix}` 的模板，
            例如 `"{persona}_relationship{suffix}.json"`
        persona: 人设名
        contact_id: 联系人 id；None/主人 → suffix 为空串

    Returns:
        展开后的文件名（**不是**完整路径）

    Examples:
        persona_scoped_path("{persona}_relationship{suffix}.json", "银狼")
            → "银狼_relationship.json"
        persona_scoped_path("{persona}_relationship{suffix}.json", "银狼", "qq:12345")
            → "银狼_relationship_qq_12345.json"
    """
    slug = contact_slug(contact_id, persona)
    suffix = f"_{slug}" if slug else ""
    return base_template.format(persona=persona, suffix=suffix)
