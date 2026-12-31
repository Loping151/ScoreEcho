"""结果下面的按钮，点了等于自己发那条指令"""
from gsuid_core.bot import enable_buttons_platform
from gsuid_core.message_models import Button
from gsuid_core.models import Event
from gsuid_core.sv import get_plugin_available_prefix

LANGS = {"chs": "简体中文", "cht": "繁體中文", "en": "English", "jp": "日本語", "kr": "한국어"}
_LABELS = {  # 顺序同 LANGS
    "save": ("存到我的面板", "存到我的面板", "Save to my panels", "マイパネルに保存", "내 패널에 저장"),
    "replace": ("替换已存面板", "替換已存面板", "Replace saved panel", "保存済みと入れ替え", "저장된 패널 교체"),
    "role": ("换角色", "換角色", "Change Resonator", "共鳴者を変更", "공명자 변경"),
    "config": ("改配置", "改配置", "Edit build", "設定を変更", "설정 변경"),
    "panels": ("我的面板", "我的面板", "My panels", "マイパネル", "내 패널"),
    "view": ("查看面板", "查看面板", "View panel", "パネルを見る", "패널 보기"),
    "redo": ("重算面板", "重算面板", "Recalculate", "再計算", "다시 계산"),
    "bind": ("绑定 UID", "綁定 UID", "Link UID", "UIDを連携", "UID 연결"),
}


class ScoreButton(Button):
    prefix = get_plugin_available_prefix("ScoreEcho")


def label(key: str, lang: str) -> str:
    return _LABELS[key][list(LANGS).index(lang or "chs")]


def has_buttons(ev: Event) -> bool:
    return ev.real_bot_id in enable_buttons_platform


def can_fill(ev: Event) -> bool:
    """指令里的 {名称} 或 {名称:默认值} 点了先弹输入框，目前只有 Discord 桥支持"""
    return has_buttons(ev) and ev.real_bot_id == "onebot:discord"
