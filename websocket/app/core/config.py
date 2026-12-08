"""
WebSocket服务配置模块

功能：
1. 继承common配置基类
2. 添加WebSocket服务特定配置
3. 从.env文件读取配置
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field

from common.core.config import BaseConfig


class WebSocketConfig(BaseConfig):
    """
    WebSocket服务配置类
    
    包含WebSocket服务特定配置：
    - 服务端口
    - 浏览器配置
    - 服务间通信URL
    """

    # 服务配置
    project_name: str = Field(default="Xianyu WebSocket Service")
    service_port: int = Field(default=8090, alias="WEBSOCKET_PORT")
    
    # 启动时是否自动连接WebSocket
    auto_start_websocket: bool = Field(default=True, alias="AUTO_START_WEBSOCKET")

    # 原始帧调试（默认关）：把「不是聊天消息」的推送帧原样落日志，
    # 排查「对方正在输入 / 对方已读」这类状态帧是否下发时临时开启。
    # 注意：配置由 pydantic 从 .env 读入，业务代码必须走 get_settings()，
    # 不能用 os.getenv（.env 不会写进进程环境，读不到）。
    im_frame_debug: bool = Field(default=False, alias="IM_FRAME_DEBUG")
    
    # 浏览器配置
    max_captcha_concurrent: int = Field(default=3, alias="MAX_CAPTCHA_CONCURRENT")
    browser_headless: bool = Field(default=True, alias="BROWSER_HEADLESS")

    # DrissionPage 滑块兜底引擎配置（代码链路已关闭，字段仅为兼容旧配置）
    captcha_drissionpage_fallback_enabled: bool = Field(
        default=False, alias="CAPTCHA_DRISSIONPAGE_FALLBACK_ENABLED"
    )
    # DrissionPage 单次验证超时（秒）
    captcha_drissionpage_timeout: int = Field(
        default=25, alias="CAPTCHA_DRISSIONPAGE_TIMEOUT"
    )
    # DrissionPage 是否无头（Docker 必须 true）
    captcha_drissionpage_headless: bool = Field(
        default=True, alias="CAPTCHA_DRISSIONPAGE_HEADLESS"
    )
    
    # 服务间通信URL
    backend_web_service_url: str = Field(
        default="http://127.0.0.1:8089",
        alias="BACKEND_WEB_SERVICE_URL"
    )

    # 票务问价桥（练习模式）：闲鱼收到问价 -> 票务 /api/ask 拿报价 -> 只记日志不真发
    ticket_bridge_enabled: bool = Field(default=False, alias="TICKET_BRIDGE_ENABLED")
    ticket_bridge_dry_run: bool = Field(default=True, alias="TICKET_BRIDGE_DRY_RUN")
    ticket_bridge_url: str = Field(
        default="http://127.0.0.1:4000", alias="TICKET_BRIDGE_URL"
    )
    # 兜底模板默认留空：认不出明星就不猜，让老板在 .env 里显式配
    # TICKET_BRIDGE_TEMPLATE_NAME，与问价台保持同一套环境变量名。
    ticket_bridge_template_name: str = Field(
        default="", alias="TICKET_BRIDGE_TEMPLATE_NAME"
    )
    ticket_bridge_timeout: float = Field(default=12.0, alias="TICKET_BRIDGE_TIMEOUT")

    # 票务桥真发挡板：只有「发消息的账号」和「收消息的账号」同时在这个名单里，
    # 才真的把查到的价回过去；其他任何情况一律只记日志不真发。
    # 用逗号分隔的 account_id。默认空 = 谁都不真发（最安全）。
    ticket_bridge_send_allow_from: str = Field(
        default="", alias="TICKET_BRIDGE_SEND_ALLOW_FROM"
    )
    ticket_bridge_send_allow_to: str = Field(
        default="", alias="TICKET_BRIDGE_SEND_ALLOW_TO"
    )

    # 票务桥真发前是否让 AI 润色：把确定报价交给 AI 说成人话，
    # 价格由引擎的闸门锁死（改价会被拦回原文）。关掉则直接发模板话术。
    ticket_bridge_ai_polish: bool = Field(
        default=True, alias="TICKET_BRIDGE_AI_POLISH"
    )

    # 人工接管灰度挡板：默认只让白名单测试号方向（allow_from -> allow_to，
    # 即 樱花飞舞 -> 保证有票）触发自动回复；真实客户一律静默、只通知由人工回，
    # 不查价、不模板、不 AI、不关键词。调通后把这项设为 false，即面向所有客户全量放开。
    ai_test_peers_only: bool = Field(
        default=True, alias="AI_TEST_PEERS_ONLY"
    )

    # 静态文件目录（共享）
    static_dir: str = Field(default="static", alias="STATIC_DIR")


@lru_cache
def get_settings() -> WebSocketConfig:
    """返回缓存的配置实例"""
    return WebSocketConfig()
