"""从闲鱼商品标题解析演出信息（艺人 / 城市 / 日期 / 场馆）。

两层：
1. 本地解析：一定能用，不联网，从标题里抽城市、日期、艺人候选。
2. 大麦公开搜索：按艺人+城市补演出名和场馆，失败只当没有，不影响主流程。

只读取公开页面，频率极低（用户点一次才请求一次），不做批量爬取。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# 常见城市：标题前缀匹配，长名放前面避免「深圳」先吃掉「深圳市」
_CITIES = [
    "香港", "澳门", "北京", "上海", "广州", "深圳", "杭州", "成都", "南京", "武汉",
    "长沙", "重庆", "西安", "苏州", "天津", "青岛", "厦门", "昆明", "贵阳", "大连",
    "沈阳", "哈尔滨", "长春", "济南", "郑州", "合肥", "南昌", "福州", "太原", "石家庄",
    "兰州", "南宁", "海口", "珠海", "佛山", "东莞", "无锡", "宁波", "温州", "常州",
    "徐州", "洛阳", "烟台", "唐山", "泉州", "中山", "惠州", "嘉兴", "金华", "绍兴",
    "台中", "台北", "高雄", "首尔", "釜山", "曼谷", "东京", "大阪", "吉隆坡", "新加坡",
]

# 标题里属于「演出类型 / 营销词」的噪音，抽艺人时要剔掉
_NOISE = [
    "演唱会", "巡回演唱会", "巡演演唱会", "音乐节", "见面会", "粉丝见面会", "签售会",
    "巡回", "巡演", "门票", "代拍", "录信息", "邀请函", "捡漏", "抢票", "出票", "收票",
    "预售", "正式开票", "官方", "正品", "包邮", "秒发", "连座", "单机", "内场", "看台",
    "一开", "二开", "三开", "明日世界", "心迹", "世界巡回", "限时", "特价", "优惠",
]

_WORDS_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z0-9&.·\-']{1,24}")


def _extract_dates(title: str) -> List[str]:
    """抽演出日期，统一成 M/D 形式。支持 2026.12.18 / 12月18号 / 12/18 / 12-18。"""
    out: List[str] = []
    text = title.replace("年", ".").replace("月", ".").replace("日", "").replace("号", "")
    # 完整日期 2026.12.18 / 2026-12-18
    for m in re.finditer(r"(?:20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", text):
        month, day = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            out.append(f"{month}/{day}")
    # 裸月日 12.18 / 12-18 / 12/18
    for m in re.finditer(r"(?<!\d)(\d{1,2})[.\-/](\d{1,2})(?!\d)", text):
        month, day = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            out.append(f"{month}/{day}")
    # 中文 X月X号（上面已经替换，这里兜底不重复）
    # 去重保序
    return list(dict.fromkeys(out))


def _extract_city(title: str) -> str:
    for c in _CITIES:
        if c in title:
            return c.replace("市", "")
    return ""


def _extract_artist(title: str, city: str = "") -> str:
    text = title
    # 去【】里的业务词、去引号里的巡演名、去年份
    text = re.sub(r"【[^】]*】", " ", text)
    text = re.sub(r"[「『\"'][^」』\"']*[」』\"']", " ", text)
    text = re.sub(r"20\d{2}", " ", text)
    text = re.sub(r"\d{1,2}[.\-/]\d{1,2}(?:[.\-/]\d{1,2})?", " ", text)
    if city:
        text = text.replace(city, " ", 1)
    for w in _NOISE:
        text = text.replace(w, " ")
    # 取第一段像人名的词：2-8 字中文，或英文+&组合（U&S / BAEKHYUN）
    candidates: List[str] = []
    for token in _WORDS_RE.findall(text):
        t = token.strip(" .&-'")
        if len(t) < 2:
            continue
        # 纯数字已排除；过滤残留噪音词
        if any(w == t for w in _NOISE):
            continue
        candidates.append(t)
    if not candidates:
        return ""
    # 优先中文名：通常就是第一个候选；「汪苏泷 明日」这种取前 4 字
    first = candidates[0]
    if re.fullmatch(r"[\u4e00-\u9fa5]{5,}", first):
        return first[:4]
    return first


def parse_title_local(title: str) -> Dict[str, Any]:
    """不联网的标题解析。返回 artist / city / dates / guess。"""
    city = _extract_city(title)
    return {
        "artist": _extract_artist(title, city),
        "city": city,
        "dates": _extract_dates(title),
        "venue": "",
        "show_name": "",
        "source": "local",
        "note": "",
    }


async def enrich_from_damai(artist: str, city: str = "") -> Dict[str, Any]:
    """按艺人+城市查大麦公开搜索接口，补演出名和场馆。失败返回空，不影响主流程。"""
    import httpx

    if not artist:
        return {}
    params = {
        "keyword": artist,
        "cty": city,
        "ctl": "演唱会",
        "sctl": "",
        "tsg": "0",
        "st": "",
        "et": "",
        "order": "1",
        "pageSize": "10",
        "currPage": "1",
        "tn": "",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Referer": "https://search.damai.cn/",
    }
    try:
        async with httpx.AsyncClient(timeout=8, headers=headers) as client:
            resp = await client.get("https://search.damai.cn/searchajax.html", params=params)
            if resp.status_code != 200:
                return {"error": f"大麦返回 {resp.status_code}"}
            data = resp.json()
        rows = ((data.get("pageData") or {}).get("resultData")) or []
        if not isinstance(rows, list) or not rows:
            return {"error": "大麦没搜到相关演出"}
        row = rows[0]
        venue = str(row.get("venue") or "").strip()
        name = str(row.get("name") or "").strip()
        times = str(row.get("showtime") or "").strip()
        result: Dict[str, Any] = {"venue": venue, "show_name": name, "show_time": times, "source": "damai"}
        # 演出时间里若有日期，补进标题解析结果（由调用方合并）
        found = []
        for m in re.finditer(r"(?:20\d{2}[-./])?(\d{1,2})[-./月](\d{1,2})", times):
            mo, d = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                found.append(f"{mo}/{d}")
        if found:
            result["dates"] = list(dict.fromkeys(found))[:12]
        return result
    except Exception as e:
        return {"error": f"大麦查询失败：{e}"}


async def parse_show_info(title: str, online: bool = True) -> Dict[str, Any]:
    """完整解析：本地必做，联网补场馆（可关）。"""
    info = parse_title_local(title)
    if online and info["artist"]:
        extra = await enrich_from_damai(info["artist"], info["city"])
        if extra.get("error"):
            info["note"] = extra["error"]
        else:
            info.update({k: v for k, v in extra.items() if v})
            if extra.get("dates"):
                info["dates"] = list(dict.fromkeys(extra["dates"] + info["dates"]))[:12]
    return info
