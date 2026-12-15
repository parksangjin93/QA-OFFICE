# -*- coding: utf-8 -*-
"""사람 없이 Claude 를 띄울 때 쓰는 환경.

`claude setup-token` 으로 받은 토큰은 사용자 환경변수 CLAUDE_CODE_OAUTH_TOKEN 에 사용자가 직접 넣는다.
작업 스케줄러나 먼저 떠 있던 프로세스는 그 변수를 못 물려받았을 수 있어서, 없으면 레지스트리(HKCU\\Environment)에서 읽어 채운다.
값은 자식 프로세스 환경으로만 넘긴다. 출력하거나 파일에 쓰지 않는다.
"""
import os

NAME = "CLAUDE_CODE_OAUTH_TOKEN"


def env():
    """자식 프로세스에 넘길 환경. 토큰이 어디에도 없으면 지금 환경 그대로다."""
    e = dict(os.environ)
    if not e.get(NAME):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                value, _ = winreg.QueryValueEx(k, NAME)
            if value:
                e[NAME] = str(value).strip()
        except (ImportError, OSError):
            pass
    return e


def source():
    """토큰이 어디서 오는지 한 단어로 (점검 출력용, 값은 돌려주지 않는다)."""
    if os.environ.get(NAME):
        return "프로세스 환경"
    return "사용자 환경변수(레지스트리)" if env().get(NAME) else "없음"
