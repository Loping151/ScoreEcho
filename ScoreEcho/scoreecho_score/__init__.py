import asyncio
import base64
import json
import math
import re
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urljoin

import httpx
from PIL import Image
from gsuid_core.bot import Bot
from gsuid_core.data_store import get_res_path
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..scoreecho_config.config import seconfig
from ..utils.database.models import ScoreUser, ScoreLangSettings
from ..utils.resource import CHAR_ALIAS_PATH, XW_CHAR_ALIAS_PATH, get_user_dir
from ..utils.charlist_draw import draw_charlist_image
from ..utils import recent
from ..utils.button import ScoreButton, can_fill, has_buttons, label
from ..utils.recent import REF_PATTERN, split_ref
from ..utils.char_utils import PATTERN, alias_to_char_name_optional
from ..utils.xwuid_bridge import (
    CW_PATTERN,
    custom_weight_fields,
    equipped_panel,
    fetch_baseinfo,
    find_xwuid_net_uid,
    get_avatar_url,
    split_weight_id,
)


sv_phantom_panel = SV("鸣潮声骸角色面板", priority=3)
sv_phantom_score = SV("鸣潮声骸评分", priority=10)
sv_phantom_analysis = SV("鸣潮声骸分析", priority=10)
sv_phantom_rank = SV("鸣潮声骸练度", priority=3)

_SSL_CONTEXT = httpx.create_ssl_context()

async def get_image(ev: Event):
    res = []
    for content in ev.content:
        if (
            content.type == "img"
            and content.data
            and isinstance(content.data, str)
            and content.data.startswith("http")
        ):
            res.append(content.data)
        elif (
            content.type == "image"
            and content.data
            and isinstance(content.data, str)
            and content.data.startswith("http")
        ):
            res.append(content.data)

    if not res and ev.image:
        res.append(ev.image)

    return res


def _get_char_info_path(user_id: str, uid: str) -> Path:
    return get_user_dir(user_id, uid) / "char_info.json"


def _load_char_info(path: Path) -> Dict[str, str]:
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}
    if "用户名" not in data:
        data["用户名"] = ""
    return data


def _load_result_data(path: Path) -> Dict[str, object]:
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}
    return data if isinstance(data, dict) else {}


def _save_result_data(path: Path, data: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _get_score_templates() -> Optional[list[str]]:
    config = seconfig.get_config("templates").data
    if not isinstance(config, list):
        return None

    templates = [str(name).strip() for name in config if str(name).strip()]
    if not templates or any(name.lower() == "all" for name in templates):
        return None
    return templates


def _get_local_alias_path() -> Optional[Path]:
    local_alias_path = seconfig.get_config("localalias").data
    if not local_alias_path:
        return XW_CHAR_ALIAS_PATH if XW_CHAR_ALIAS_PATH.exists() else None
    if local_alias_path.startswith("."):
        candidate = get_res_path() / local_alias_path[2:]
    else:
        candidate = Path(local_alias_path)
    if candidate.exists():
        return candidate
    return XW_CHAR_ALIAS_PATH if XW_CHAR_ALIAS_PATH.exists() else candidate


def _check_alias_path() -> Optional[str]:
    """检查别名文件路径是否存在"""
    alias_path = _get_alias_path()
    if not alias_path or not alias_path.exists():
        return f"别名文件不存在：{alias_path}"
    return None


def _get_alias_path() -> Path:
    """获取别名文件路径，优先使用本地路径"""
    local_path = _get_local_alias_path()
    if local_path and local_path.exists():
        return local_path
    # 兼容：如果本地不存在，尝试使用本插件的别名资源
    if CHAR_ALIAS_PATH.exists():
        return CHAR_ALIAS_PATH
    # 最后尝试 XWUID 的别名资源
    if XW_CHAR_ALIAS_PATH.exists():
        return XW_CHAR_ALIAS_PATH
    return CHAR_ALIAS_PATH  # 返回默认路径（即使不存在）


def _replace_alias(command_str: str, alias_path: Path) -> Tuple[str, Optional[str]]:
    """把「换」之前的角色别名换成角色名；「换」之后的武器、合鸣、声骸名不动"""
    names: Dict[str, str] = {}
    try:
        with open(alias_path, "r", encoding="utf-8") as f:
            for char_name, aliases in json.load(f).items():
                for alias in filter(None, aliases):
                    names.setdefault(alias, char_name)
    except Exception as e:
        logger.error(f"[鸣潮评分·别名] 加载本地别名文件失败: {e}")
    if not names:
        return command_str, None

    pattern = "|".join(
        rf"(?<![a-zA-Z]){re.escape(alias)}(?![a-zA-Z])" if alias.isascii() else re.escape(alias)
        for alias in sorted(names, key=len, reverse=True)
    )
    role_end = re.search(r"[换換]|$", command_str).start()
    match = re.compile(pattern).search(command_str, 0, role_end)
    if not match:
        return command_str, None
    char_name = names[match[0]]
    logger.info(f"[鸣潮评分·别名] 替换别名: {match[0]} -> {char_name}")
    return command_str[: match.start()] + char_name + command_str[match.end() :], char_name


def _extract_role_from_command(command_str: str) -> str:
    parts = command_str.split("换")[0].replace("分析", "").strip().split()
    return parts[0] if parts else ""


async def _fetch_image_bytes(client: httpx.AsyncClient, source: str) -> bytes:
    """读取图片源，支持 http(s) 链接、data:image、base64:// 和纯 base64"""
    if source.startswith(("http://", "https://")):
        resp = await client.get(source)
        resp.raise_for_status()
        return resp.content

    if source.startswith("data:image/"):
        source = source.split(",", 1)[-1]
    elif source.startswith("base64://"):
        source = source.removeprefix("base64://")

    try:
        return base64.b64decode(source.strip(), validate=True)
    except Exception as e:
        raise ValueError(f"无法识别图片来源: {source[:50]!r}") from e


_MAX_IMAGE_BYTES = 2 * 1024 * 1024
_MAX_IMAGE_PIXELS = 3840 * 2160


def _compress_image(image_bytes: bytes) -> bytes:
    with Image.open(BytesIO(image_bytes)) as img:
        if img.mode not in ("RGB",):
            img = img.convert("RGB")

        scale = min(1.0, math.sqrt(_MAX_IMAGE_PIXELS / (img.width * img.height)))
        while True:
            resized = img
            if scale < 1:
                size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
                resized = img.resize(size, Image.Resampling.LANCZOS)

            output_buffer = BytesIO()
            resized.save(output_buffer, format="WEBP", quality=100)
            if output_buffer.tell() < _MAX_IMAGE_BYTES:
                return output_buffer.getvalue()
            scale *= math.sqrt(_MAX_IMAGE_BYTES / output_buffer.tell()) * 0.9


async def _encode_images(upload_images):
    images_b64 = []
    async with httpx.AsyncClient(timeout=10.0, verify=_SSL_CONTEXT) as client:
        for image_source in upload_images:
            image_bytes = await _fetch_image_bytes(client, image_source)
            compressed_image_bytes = await asyncio.to_thread(_compress_image, image_bytes)
            images_b64.append(base64.b64encode(compressed_image_bytes).decode("utf-8"))
    return images_b64


async def _load_images(bot: Bot, ev: Event, ref: str, saved: Optional[Path] = None) -> list[str]:
    """本次发的图 > 按钮编号对应的图 > 已存面板的原图；都没有就回一句，返回空"""
    is_group = ev.group_id is not None
    try:
        images = await _encode_images(await get_image(ev))
        if images:
            return images
    except httpx.RequestError as e:
        logger.error(f"[鸣潮评分] 下载图片失败: {e}")
        await bot.send(_format_msg("下载图片失败，请稍后再试。", is_group), at_sender=is_group)
        return []
    except Exception as e:
        logger.error(f"[鸣潮评分] 图片处理失败: {e}")
        await bot.send(_format_msg("图片处理失败，请稍后再试。", is_group), at_sender=is_group)
        return []
    images = recent.load(ref).get("images") if ref else _load_result_data(saved).get("images") if saved else None
    if not images:
        msg = "这张截图过期了，请重新发图" if ref else "请在发送命令的同时附带声骸截图哦"
        await bot.send(_format_msg(msg, is_group), at_sender=is_group)
    return images or []


async def rerun(bot: Bot, ev: Event, ref: str, kind: str = "") -> bool:
    """换了语言、配置或刚绑定 UID，把编号对应的那次重做一遍；过期返回 False"""
    record = recent.load(ref)
    if not record:
        return False
    if (kind or record["kind"]) == "分析":
        await run_analysis(bot, ev, await _resolve_score_uid(ev), record["command"], record["images"])
    else:
        await run_score(bot, ev, record["command"], record["images"])
    return True


def _source_path(user_dir: Path, char: str) -> Path:
    return user_dir / f"{char}.source.json"


def _save_panel(user_dir: Path, char: str, image: bytes, scores: Optional[list], images_b64: list[str]) -> None:
    """面板图、分数和原图一起存，之后不发图也能重算"""
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / f"{char}.webp").write_bytes(image)
    _source_path(user_dir, char).write_text(json.dumps({"images": images_b64}), encoding="utf-8")
    if scores is not None:
        result_path = user_dir / "result.json"
        _save_result_data(result_path, {**_load_result_data(result_path), char: scores})


_NO_ROLE_RE = re.compile(r"\s*(?:$|[换換]|cw_|[134]\s*c|c(?:ost)?\s*[134])", re.IGNORECASE)


def _config_button(char: str, info: str, lang: str, ref: str = "") -> ScoreButton:
    """点了弹输入框，默认填着现在的配置"""
    default = re.sub(r"[换:{}]", "", info) or "角色满链 武器满精"
    return ScoreButton(label("config", lang), f"分析设置{char}信息 {{配置:{default}}} {ref}".strip())


async def _ask_bind(bot: Bot, ev: Event, record: Dict[str, Any]) -> None:
    is_group = ev.group_id is not None
    msg = _format_msg("请先使用分析绑定UID", is_group)
    if not can_fill(ev):
        return await bot.send(msg, at_sender=is_group)
    ref = await asyncio.to_thread(recent.save, {"user_id": ev.user_id, **record})
    lang = await ScoreLangSettings.get_lang(ev.user_id)
    await bot.send_option(msg, [ScoreButton(label("bind", lang), f"分析绑定{{UID}} {ref}")], at_sender=is_group)


async def _send_result(
    bot: Bot, ev: Event, uid: Optional[str], data: Dict[str, Any], record: Dict[str, Any], role_name: str = ""
) -> None:
    """发结果图。分析时写了角色(role_name)就存成面板；有按钮的平台上，已有不同的面板先问要不要换"""
    image = base64.b64decode(data["result_image_base64"])
    char, scores = data.get("matched_character") or role_name, data.get("score_results")
    user_dir = get_user_dir(ev.user_id, uid) if uid else None
    old = _load_result_data(user_dir / "result.json").get(char) if user_dir else None
    buttons_on = has_buttons(ev)

    pending = scores is not None and not (role_name and (not buttons_on or old in (None, scores)))
    if role_name and user_dir and not pending:
        await asyncio.to_thread(_save_panel, user_dir, char, image, scores, record["images"])
    if not buttons_on:
        return await bot.send(image)

    record["user_id"] = ev.user_id
    if scores is not None and _NO_ROLE_RE.match(record["command"]):
        record["command"] = f"{char} {record['command']}".strip()  # 重做时按这次认出的角色
    if pending:
        record["panel"] = {"char": char, "scores": scores, "image": data["result_image_base64"]}
    ref = await asyncio.to_thread(recent.save, record)

    lang = await ScoreLangSettings.get_lang(ev.user_id)
    buttons = []
    if pending:
        text = label("replace", lang) + f" {sum(old):.1f} → {sum(scores):.1f}" if old else label("save", lang)
        buttons.append(ScoreButton(text, f"分析保存面板 {ref}"))
    if can_fill(ev):
        buttons.append(ScoreButton(label("role", lang), f"{record['kind']}{{角色}} {ref}"))
        if user_dir and scores is not None:
            info = _load_char_info(user_dir / "char_info.json").get(char, "")
            buttons.append(_config_button(char, info, lang, ref))
    if user_dir and scores is not None:
        buttons.append(ScoreButton(label("panels", lang), "分析练度"))
    buttons.append(ScoreButton("Language", f"分析设置语言 {ref}"))
    await bot.send_option(image, buttons)


@sv_phantom_panel.on_regex(rf"^分析保存面板\s*(?P<ref>{REF_PATTERN})$", block=True)
async def save_panel_handler(bot: Bot, ev: Event):
    is_group = ev.group_id is not None
    return await save_pending(bot, ev, recent.load(ev.regex_dict["ref"]), is_group)


async def save_pending(bot: Bot, ev: Event, record: Dict[str, Any], is_group: bool) -> None:
    panel = record.get("panel")
    if not panel:
        return await bot.send(_format_msg("这张面板过期了，请重新发图", is_group), at_sender=is_group)
    if record["user_id"] != ev.user_id:
        return await bot.send(_format_msg("这是别人的面板，存自己的请发自己的截图", is_group), at_sender=is_group)
    uid = await _resolve_score_uid(ev)
    if not uid:
        return await _ask_bind(bot, ev, record)
    char = panel["char"]
    await asyncio.to_thread(
        _save_panel, get_user_dir(ev.user_id, uid), char, base64.b64decode(panel["image"]), panel["scores"], record["images"]
    )
    lang = await ScoreLangSettings.get_lang(ev.user_id)
    buttons = [ScoreButton(label("view", lang), f"分析{char}面板"), ScoreButton(label("panels", lang), "分析练度")]
    await bot.send_option(_format_msg(f"{char}面板已保存", is_group), buttons, at_sender=is_group)


async def _get_bound_uid(ev: Event) -> Optional[str]:
    return await ScoreUser.get_uid_by_game(ev.user_id, ev.bot_id)


async def _resolve_score_uid(ev: Event) -> Optional[str]:
    """获取 ScoreEcho 当前 UID。

    若 xwuid 上绑定了国际服 UID 且本表里没有，自动添加并切换；
    若已存在则保持用户当前在 ScoreEcho 切换的 UID 不动。
    """
    user_id = ev.user_id
    bot_id = ev.bot_id

    xw_net_uid = await find_xwuid_net_uid(user_id, bot_id)
    if xw_net_uid:
        score_uids = await ScoreUser.get_uid_list_by_game(user_id, bot_id) or []
        if xw_net_uid not in score_uids:
            code = await ScoreUser.insert_uid(user_id, bot_id, xw_net_uid, ev.group_id)
            if code in (0, -2):
                await ScoreUser.switch_uid_by_game(user_id, bot_id, xw_net_uid)
            logger.info(f"[鸣潮评分·UID解析] 自动从 xwuid 添加国际服 UID {xw_net_uid}")

    return await ScoreUser.get_uid_by_game(user_id, bot_id)


async def _build_user_data(
    ev: Event, uid: str, char_user_name: str = ""
) -> Dict[str, object]:
    """组装传给评分/分析 API 的 ``user_data``。

    若当前 UID 在 xwuid 上能拉到 launcher 面板，叠加联觉/索拉等阶；
    头像始终用 QQ 头像（user_id 非数字则不带）。
    """
    user_data: Dict[str, object] = {"uid": uid}
    user_name = char_user_name

    info = await fetch_baseinfo(ev.user_id, ev.bot_id, uid)
    if info:
        if not user_name and info.get("role_name"):
            user_name = str(info["role_name"])
        if info.get("union_level") is not None:
            user_data["union_level"] = info["union_level"]
        if info.get("world_level") is not None:
            user_data["world_level"] = info["world_level"]

    if user_name:
        user_data["user_name"] = user_name

    avatar = get_avatar_url(ev)
    if avatar:
        user_data["avatar_url"] = avatar

    return user_data


@sv_phantom_panel.on_regex(
    rf"^分析\s*(?P<char>{PATTERN})\s*(?P<type>面板|面包|麵包|🍞|card)$",
    block=True,
)
async def score_role_panel(bot: Bot, ev: Event):
    is_group = ev.group_id is not None
    uid = await _get_bound_uid(ev)
    if not uid:
        return await bot.send(_format_msg("请先使用分析绑定UID后再查看面板", is_group), at_sender=is_group)

    alias_path = _get_alias_path()
    if not alias_path.exists():
        return await bot.send(_format_msg(f"别名文件不存在：{alias_path}", is_group), at_sender=is_group)

    raw_name = ev.regex_dict.get("char") if isinstance(ev.regex_dict, dict) else None
    if not raw_name:
        return await bot.send(_format_msg("请提供角色名", is_group), at_sender=is_group)

    role_name = alias_to_char_name_optional(alias_path, raw_name)
    if not role_name:
        return await bot.send(_format_msg("未找到对应的角色别名，请检查输入", is_group), at_sender=is_group)
    user_dir = get_user_dir(ev.user_id, uid)
    panel_path = user_dir / f"{role_name}.webp"
    if not panel_path.exists():
        return await bot.send(_format_msg("用户没有该角色面板图片，请使用分析指令获取", is_group), at_sender=is_group)
    buttons = []
    if _source_path(user_dir, role_name).exists():
        lang = await ScoreLangSettings.get_lang(ev.user_id)
        buttons.append(ScoreButton(label("redo", lang), f"分析{role_name}"))
        if can_fill(ev):
            info = _load_char_info(user_dir / "char_info.json").get(role_name, "")
            buttons.append(_config_button(role_name, info, lang))
    await bot.send_option(panel_path.read_bytes(), buttons)


@sv_phantom_panel.on_regex(
    rf"^分析\s*[删刪]除\s*(?P<char>{PATTERN})\s*(?P<type>面板|面包|麵包|🍞|card)$",
    block=True,
)
async def delete_role_panel(bot: Bot, ev: Event):
    is_group = ev.group_id is not None
    uid = await _get_bound_uid(ev)
    if not uid:
        return await bot.send(_format_msg("请先使用分析绑定UID后再删除面板", is_group), at_sender=is_group)

    alias_path = _get_alias_path()
    if not alias_path.exists():
        return await bot.send(_format_msg(f"别名文件不存在：{alias_path}", is_group), at_sender=is_group)

    raw_name = ev.regex_dict.get("char") if isinstance(ev.regex_dict, dict) else None
    if not raw_name:
        return await bot.send(_format_msg("请提供角色名", is_group), at_sender=is_group)

    role_name = alias_to_char_name_optional(alias_path, raw_name)
    if not role_name:
        return await bot.send(_format_msg("未找到对应的角色别名，请检查输入", is_group), at_sender=is_group)

    user_dir = get_user_dir(ev.user_id, uid)
    panel_path = user_dir / f"{role_name}.webp"
    result_path = user_dir / "result.json"

    panel_exists = panel_path.exists()
    score_exists = False

    if panel_exists:
        try:
            panel_path.unlink()
            _source_path(user_dir, role_name).unlink(missing_ok=True)
            logger.info(f"[鸣潮评分·删除面板] 已删除面板图片: {panel_path}")
        except Exception as e:
            logger.error(f"[鸣潮评分·删除面板] 删除面板图片失败: {e}")
            return await bot.send(_format_msg(f"删除面板图片失败: {e}", is_group), at_sender=is_group)

    if result_path.exists():
        result_data = _load_result_data(result_path)
        if role_name in result_data:
            score_exists = True
            del result_data[role_name]
            _save_result_data(result_path, result_data)
            logger.info(f"[鸣潮评分·删除面板] 已删除评分数据: {role_name}")

    if not panel_exists and not score_exists:
        return await bot.send(_format_msg(f"未找到{role_name}的面板数据", is_group), at_sender=is_group)

    msg_parts = []
    if panel_exists:
        msg_parts.append("面板图片")
    if score_exists:
        msg_parts.append("评分数据")

    msg = f"已成功删除{role_name}的" + "和".join(msg_parts)
    return await bot.send(_format_msg(msg, is_group), at_sender=is_group)


def _get_rating(total_score: float) -> str:
    """根据总分判断评级"""
    if total_score >= 210:
        return "SSS"
    elif total_score >= 195:
        return "SS"
    elif total_score >= 175:
        return "S"
    elif total_score >= 150:
        return "A"
    elif total_score >= 120:
        return "B"
    else:
        return "C"


def _format_msg(msg: str, is_group: bool) -> str:
    """根据聊天类型格式化消息"""
    if is_group:
        return " " + msg
    return msg


async def _send_weight_notices(bot: Bot, notices: list[str]) -> None:
    if not notices:
        return
    try:
        await bot.send("\n".join(f"[鸣潮] {n}" for n in notices))
    except Exception as e:
        logger.warning(f"[鸣潮评分] 权重提示发送失败: {e}")


async def _fetch_replace_hint(
    ev: Event, uid: Optional[str], client: httpx.AsyncClient, headers: Dict[str, str], data: Dict[str, Any]
) -> Optional[str]:
    """评分的声骸能换掉该角色身上哪一个，没有提升返回 None"""
    equipped = await equipped_panel(ev, uid, data.get("matched_character"))
    if not equipped:
        return None
    try:
        response = await client.post(
            urljoin(seconfig.get_config("endpoint").data, "replace_hint"),
            headers=headers,
            json={"replace_id": data["replace_id"], "equipped": equipped},
            timeout=10.0,
        )
        response.raise_for_status()
        return response.json().get("replace_hint")
    except Exception as e:
        logger.warning(f"[鸣潮评分·评分] 获取替换提示失败: {e}")
        return None


def _http_error_msg(e: httpx.HTTPStatusError) -> str:
    try:
        detail = e.response.json().get("detail", "无详细信息")
    except Exception:
        return f"API 请求失败，服务器返回错误码: {e.response.status_code}\n原始响应: {e.response.text}"
    if e.response.status_code == 400 and isinstance(detail, str):
        return detail
    return f"API 请求失败，服务器返回错误码: {e.response.status_code}\n错误信息: {detail}"


@sv_phantom_rank.on_fullmatch(
    ("分析练度", "分析練度", "分析练度统计", "分析練度統計"),
    block=True,
    to_ai="""查询自己鸣潮账号的练度统计（基于 ScoreEcho 评分结果）。

当用户问「分析练度 / 我练度怎样（ScoreEcho 版）」时调用。
需要用户已通过 ScoreEcho 评分过角色（用「分析」命令对面板图评过分）。返回各角色总分+评级。

Args:
    text: 无需参数，留空即可。
""",
)
async def score_phantom_rank(bot: Bot, ev: Event):
    uid = await _get_bound_uid(ev)
    if not uid:
        msg = "请先使用分析绑定UID后再查看练度统计"
        return await bot.send(msg, at_sender=False)

    user_dir = get_user_dir(ev.user_id, uid)
    result_path = user_dir / "result.json"
    result_data = _load_result_data(result_path)

    if not result_data:
        msg = "暂无评分数据，请先使用分析指令生成评分数据"
        return await bot.send(msg, at_sender=False)

    # 格式化输出：角色-总分-评级
    msg_lines = ["=== 鸣潮声骸练度统计 ==="]
    for role_name, scores in result_data.items():
        if isinstance(scores, list) and scores:
            total_score = sum(scores)
            rating = _get_rating(total_score)
            msg_lines.append(f"{role_name}: 总分{total_score:.2f} [{rating}]")
        else:
            msg_lines.append(f"{role_name}: 数据格式异常")

    msg = "\n".join(msg_lines)
    buttons = [ScoreButton(name, f"分析{name}面板") for name in result_data if (user_dir / f"{name}.webp").exists()]
    return await bot.send_option(msg, buttons)

@sv_phantom_score.on_command(("评分", "評分", "查分", "pf"), block=True)
@sv_phantom_score.on_regex(
    (
        rf"^(?!.*换)({PATTERN})\s*(?:[cC](?:[oO][sS][tT])?\s*([134])|([134])\s*[cC](?:[oO][sS][tT])?)\s*({PATTERN})?\s*({CW_PATTERN})?$",
        rf"^({PATTERN})(?:评分|評分|查分)\s*({CW_PATTERN})?$",
    ),
    block=True,
)
async def score_phantom_handler(bot: Bot, ev: Event):
    is_group = ev.group_id is not None
    alias_error = _check_alias_path()
    if alias_error:
        await bot.send(_format_msg(alias_error, is_group), at_sender=is_group)
        return

    if ev.regex_group:
        command_str = ' '.join(g for g in ev.regex_group if g)
    else:
        command_str = ev.text.strip()
    command_str, ref = split_ref(command_str)
    images_b64 = await _load_images(bot, ev, ref)
    if images_b64:
        await run_score(bot, ev, command_str, images_b64)


async def run_score(bot: Bot, ev: Event, command_str: str, images_b64: list[str]) -> None:
    is_group = ev.group_id is not None
    text = command_str
    command_str, explicit_cw = split_weight_id(command_str)

    alias_path = _get_local_alias_path()
    matched_name = None
    if alias_path:
        command_str, matched_name = _replace_alias(command_str, alias_path)

    logger.info(f"[鸣潮评分·评分] 准备发送评分请求，命令参数: {command_str}, 指定权重: {explicit_cw}")

    headers = {
        "Authorization": f"Bearer {seconfig.get_config('xwtoken').data}",
        "Content-Type": "application/json",
    }
    user_lang = await ScoreLangSettings.get_lang(ev.user_id)
    payload: Dict[str, object] = {
        "command_str": command_str,
        "images_base64": images_b64,
        "with_replace_id": True,
    }
    templates = _get_score_templates()
    if templates:
        payload["templates"] = templates

    uid = await _resolve_score_uid(ev)
    if uid:
        char_info = _load_char_info(_get_char_info_path(ev.user_id, uid))
        user_data = await _build_user_data(ev, uid, char_info.get("用户名", "").strip())
        payload["user_data"] = user_data

    if user_lang:
        payload["lang"] = user_lang

    weight_fields, notices = await custom_weight_fields(ev, uid, matched_name, explicit_cw)
    payload.update(weight_fields)
    await _send_weight_notices(bot, notices)

    equipped = await equipped_panel(ev, uid, matched_name)
    if equipped:
        payload["equipped"] = equipped

    try:
        async with httpx.AsyncClient(timeout=60.0, verify=_SSL_CONTEXT) as client:
            response = await client.post(
                seconfig.get_config("endpoint").data,
                headers=headers,
                json=payload,
                timeout=20.0,
            )
            response.raise_for_status()

            data = response.json()
            message = data.get("message")
            result_image_b64 = data.get("result_image_base64")

            logger.info(f"[鸣潮评分·评分] API 响应消息: {message}")

            if result_image_b64:
                await _send_result(bot, ev, uid, data, {"kind": "评分", "command": text, "images": images_b64})
                hint = data.get("replace_hint")
                if data.get("replace_id") and data.get("matched_character") != matched_name:
                    hint = await _fetch_replace_hint(ev, uid, client, headers, data)
                if hint:
                    await bot.send(_format_msg(f"[鸣潮] {hint}", is_group), at_sender=is_group)
            else:
                await bot.send(_format_msg(f"处理完成，但未能生成图片：\n{message}", is_group), at_sender=is_group)

    except httpx.HTTPStatusError as e:
        error_msg = _http_error_msg(e)
        logger.error(f"[鸣潮评分·评分] {error_msg}")
        await bot.send(_format_msg(error_msg, is_group), at_sender=is_group)

    except httpx.RequestError as e:
        logger.error(f"[鸣潮评分·评分] 网络请求失败: {e}")
        await bot.send(_format_msg(f"连接评分服务器失败。\n错误: {e}", is_group), at_sender=is_group)

    except Exception as e:
        logger.exception(f"[鸣潮评分·评分] 处理评分时发生未知错误: {e}")
        await bot.send(_format_msg(f"未知错误。联系小维\n错误详情: {e}", is_group), at_sender=is_group)


@sv_phantom_analysis.on_command(("分析",), block=True)
async def analyze_phantom_handler(bot: Bot, ev: Event):
    is_group = ev.group_id is not None
    alias_error = _check_alias_path()
    if alias_error:
        await bot.send(_format_msg(alias_error, is_group), at_sender=is_group)
        return

    command_str, ref = split_ref(ev.text.strip())
    uid = await _resolve_score_uid(ev)
    saved = None
    if uid and command_str:
        name = _replace_alias(split_weight_id(command_str)[0], _get_alias_path())[1]
        saved = name and _source_path(get_user_dir(ev.user_id, uid), name)
    images_b64 = await _load_images(bot, ev, ref, saved)
    if images_b64:
        await run_analysis(bot, ev, uid, command_str, images_b64)


async def run_analysis(bot: Bot, ev: Event, uid: Optional[str], command_str: str, images_b64: list[str]) -> None:
    is_group = ev.group_id is not None
    text = command_str
    if not uid:
        await _ask_bind(bot, ev, {"kind": "分析", "command": text, "images": images_b64})
        return

    command_str, explicit_cw = split_weight_id(command_str)
    has_args = bool(command_str)
    alias_path = _get_local_alias_path()
    matched_name = None
    if alias_path:
        command_str, matched_name = _replace_alias(command_str, alias_path)

    char_info_path = _get_char_info_path(ev.user_id, uid)
    char_info = _load_char_info(char_info_path)
    user_name = char_info.get("用户名", "").strip()
    role_name = _extract_role_from_command(command_str)
    if role_name:
        alias_path = _get_alias_path()
        resolved_name = alias_to_char_name_optional(alias_path, role_name)
        role_name = matched_name or resolved_name or role_name
    role_info = char_info.get(matched_name, "").strip() if role_name else ""
    if role_info:
        command_str = f"{command_str} {role_info}".strip()

    logger.info(f"[鸣潮评分·分析] 准备发送分析请求，命令参数: {command_str}, 是否有参数: {has_args}")

    headers = {
        "Authorization": f"Bearer {seconfig.get_config('xwtoken').data}",
        "Content-Type": "application/json",
    }
    user_data = await _build_user_data(ev, uid, user_name)
    analysis_lang = await ScoreLangSettings.get_lang(ev.user_id)
    payload: Dict[str, object] = {
        "command_str": command_str,
        "images_base64": images_b64,
        "user_data": user_data,
    }
    templates = _get_score_templates()
    if templates:
        payload["templates"] = templates
    if analysis_lang:
        payload["lang"] = analysis_lang
    weight_fields, notices = await custom_weight_fields(ev, uid, role_name or None, explicit_cw)
    payload.update(weight_fields)
    await _send_weight_notices(bot, notices)

    try:
        async with httpx.AsyncClient(timeout=60.0, verify=_SSL_CONTEXT) as client:
            response = await client.post(
                seconfig.get_config("endpoint").data,
                headers=headers,
                json=payload,
                timeout=20.0,
            )
            response.raise_for_status()

            data = response.json()
            message = data.get("message")
            result_image_b64 = data.get("result_image_base64")

            logger.info(f"[鸣潮评分·分析] API 响应消息: {message}")

            if result_image_b64:
                record = {"kind": "分析", "command": text, "images": images_b64}
                await _send_result(bot, ev, uid, data, record, role_name if has_args else "")
            else:
                await bot.send(_format_msg(f"处理完成，但未能生成图片：\n{message}", is_group), at_sender=is_group)

    except httpx.HTTPStatusError as e:
        error_msg = _http_error_msg(e)
        logger.error(f"[鸣潮评分·分析] {error_msg}")
        await bot.send(_format_msg(error_msg, is_group), at_sender=is_group)

    except httpx.RequestError as e:
        logger.error(f"[鸣潮评分·分析] 网络请求失败: {e}")
        await bot.send(_format_msg(f"连接评分服务器失败。\n错误: {e}", is_group), at_sender=is_group)

    except Exception as e:
        logger.exception(f"[鸣潮评分·分析] 处理分析时发生未知错误: {e}")
        await bot.send(_format_msg(f"未知错误。联系小维\n错误详情: {e}", is_group), at_sender=is_group)
