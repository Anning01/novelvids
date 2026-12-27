"""Explain a provider moderation rejection in a way the user can act on.

gpt-image 一类模型把「提示词未过审」和「生成的画面被判暴力」都报成 HTTP 400，
原文常是英文，既不说拦在哪一步，也不说该改哪个词；同一提示词重试必然再失败——
但界面上只给了「重新生成」，用户会反复撞同一堵墙。这里统一识别这类 4xx，
把命中的敏感词指出来，并说明重试无效。
"""

MARKERS = (
    "guardrail", "content policy", "content_policy", "moderation", "safety system",
    "violat", "unsafe content", "sensitive content", "content management policy",
    "内容政策", "内容安全", "安全策略", "审核", "违规", "违反",
)

# 子串匹配：只收具体到不至于误伤的写法（「血脉」「血统」不在此列）。
BLOOD_AND_VIOLENCE = (
    "血渍", "血迹", "血痕", "血泊", "鲜血", "滴血", "渗血", "抹血", "流血", "血污", "血肉模糊",
    "伤口", "刀伤", "枪伤", "鞭打", "杖责", "刑具", "尸体", "尸身", "断肢", "残肢", "内脏",
    "剖开", "刺穿", "割喉", "砍下", "殴打", "殴打致死",
    "blood", "bloody", "gore", "gory", "wound", "wounds", "corpse", "dead body",
    "severed", "gunshot", "stab", "mutilat", "decapitat",
)

# 上游在「图已经画出来、但画面被判违规」时的固定说法。
OUTPUT_HINTS = ("image we created", "the image we created", "generated image", "生成的图片", "生成的画面")

MAX_REPORTED_TERMS = 5


def is_rejection(provider_error: str) -> bool:
    """True when the provider refused for content reasons rather than for a technical fault."""
    text = (provider_error or "").casefold()
    return any(marker in text for marker in MARKERS)


def matched_terms(prompt: str) -> list[str]:
    """Report the words a rewrite should drop; the table is ordered by severity."""
    text = prompt or ""
    lowered = text.casefold()
    found = []
    for term in BLOOD_AND_VIOLENCE:
        hit = term.casefold()
        if (term in text if not term.isascii() else hit in lowered) and term not in found:
            found.append(term)
            if len(found) >= MAX_REPORTED_TERMS:
                break
    return found


def explanation(provider_error: str, prompt: str) -> str:
    """A Chinese, actionable replacement for the provider's raw guardrail text."""
    stage = ("模型生成的画面被判为含暴力内容" if any(hint in (provider_error or "").casefold()
             for hint in OUTPUT_HINTS) else "提示词未通过内容审核")
    terms = matched_terms(prompt)
    if terms:
        advice = (f"提示词里的「{'、'.join(terms)}」容易触发暴力/血腥审核，"
                  "请改成不含血液的写法（例如「擦伤已结痂、淡青淤痕、脸色苍白」）后再生成。")
    else:
        advice = "提示词里没有常见的敏感词，可能是参考图或画面本身被判违规，请更换参考图或弱化伤痕、打斗类描述后再生成。"
    return (f"生图被内容审核拦截：{stage}。{advice}"
            f"同一提示词直接重试仍会被拦。上游原文：{(provider_error or '').strip()[:200]}")
