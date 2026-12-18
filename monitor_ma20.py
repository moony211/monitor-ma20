"""
직장인 주식 스터디용 - 관심종목 20일선 지지 양봉 텔레그램 알림 스크립트

[사전 준비]
1. 라이브러리 설치:
   pip install finance-datareader pandas requests python-dotenv

2. 텔레그램 봇 생성 및 환경변수 설정:
   - 텔레그램에서 '@BotFather' 검색 -> /newbot 명령어로 봇 생성 후 TOKEN 발급
   - 생성한 봇에게 아무 메시지나 1번 보낸 뒤, 브라우저에서 아래 주소 접속해 'id' 확인:
     https://api.telegram.org/bot<발급받은_TOKEN>/getUpdates
   - 스크립트와 같은 폴더의 .env 파일에 아래처럼 설정:
     TELEGRAM_BOT_TOKEN=여기에_봇_토큰
     TELEGRAM_CHAT_ID=여기에_챗_아이디
   - GitHub Actions에서는 Repository secrets에 등록하고 workflow에서 환경변수로 전달하세요.

3. 실행:
   python monitor_ma20.py
   (장 마감 후 데이터 반영이 완료되는 평일 오후 4시 이후 실행 권장)
"""

from __future__ import annotations

import os
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import FinanceDataReader as fdr
import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().with_name(".env"))

# 스터디에서 기업 분석을 마친 관심종목을 여기에 추가하세요. ("종목코드/티커": "종목명")
WATCHLIST: dict[str, str] = {
    "278470": "에이피알",
    "017670": "SK텔레콤",
    "005930": "삼성전자",
    "196170": "알테오젠",
    "009150": "삼성전기",
    "TJX": "TJX 컴퍼니즈",
    "329180": "HD현대중공업",
    # "035420": "NAVER",
}

# 조건 파라미터 (필요에 따라 조정 가능)
NEAR_MA20_LOW_PCT = 0.03  # 장중 저가가 20일선 대비 +3% 이내까지 눌렸는지
MAX_DISPARITY_PCT = 0.05  # 종가가 20일선 대비 +5% 이내인지 (너무 멀리 날아간 종목 제외)


def format_price(value: float, code: str) -> str:
    """국내 종목코드(숫자)는 원화, 영문 티커는 달러 소수점 둘째 자리로 포맷."""
    if code.isdigit():
        return f"{value:,.0f}원"
    return f"${value:,.2f}"


def check_ma20_support(code: str, name: str) -> str | None:
    """최근 일봉을 조회해 '20일선 연속 안착 + 눌림목 지지 양봉' 조건 충족 시 요약 문자열을 반환."""
    now_kst = datetime.now(ZoneInfo("Asia/Seoul"))
    start_date = (now_kst - timedelta(days=90)).strftime("%Y-%m-%d")
    df = fdr.DataReader(code, start_date)

    if df is None or len(df) < 22:
        print(f"[건너뜀] {name}({code}): 데이터가 충분하지 않습니다.")
        return None

    df = df.copy()

    # 예약 실행이 다음 날 장중까지 밀리면 오늘의 미완성 일봉이 섞인다.
    # 해당 시장 현지시각 오후 4시 전에는 오늘 행을 버리고, 마지막으로 마감된 거래일을 평가한다.
    # 국내 종목은 서울, 영문 티커(미국 종목)는 뉴욕 시간을 기준으로 한다.
    market_now = (
        now_kst if code.isdigit() else datetime.now(ZoneInfo("America/New_York"))
    )
    if df.index[-1].date() == market_now.date() and market_now.time() < time(16, 0):
        df = df.iloc[:-1]
        if len(df) < 22:
            print(f"[건너뜀] {name}({code}): 마감된 데이터가 충분하지 않습니다.")
            return None

    df["MA20"] = df["Close"].rolling(window=20).mean()
    df = df.dropna(subset=["MA20"])

    today = df.iloc[-1]
    yesterday = df.iloc[-2]
    trade_date = df.index[-1].strftime("%Y-%m-%d")

    close_price = float(today["Close"])
    open_price = float(today["Open"])
    low_price = float(today["Low"])
    ma20 = float(today["MA20"])
    volume = int(today["Volume"])

    # 1) 어제와 오늘 모두 종가가 20일선 위 (1일짜리 속임수 돌파 제외)
    above_ma20_2days = close_price >= ma20 and float(yesterday["Close"]) >= float(
        yesterday["MA20"]
    )

    # 2) 양봉 마감
    is_bullish = close_price > open_price

    # 3) 20일선 부근 눌림목 지지 (저가가 20일선 근처까지 닿았고, 종가 이격도 과도하지 않음)
    disparity = (close_price - ma20) / ma20
    near_ma20 = (
        low_price <= ma20 * (1 + NEAR_MA20_LOW_PCT)
        and 0 <= disparity <= MAX_DISPARITY_PCT
    )

    if above_ma20_2days and is_bullish and near_ma20:
        return (
            f"📌 <b>{name} ({code})</b> [{trade_date}]\n"
            f"• 종가: {format_price(close_price, code)} "
            f"(시가 {format_price(open_price, code)} / 저가 {format_price(low_price, code)})\n"
            f"• 20일선: {format_price(ma20, code)} (이격도 +{disparity * 100:.2f}%)\n"
            f"• 거래량: {volume:,}주\n"
            f"👉 20일선 위 안착 및 지지 양봉 포착"
        )

    return None


def send_telegram_message(text: str) -> None:
    """텔레그램 봇으로 메시지를 전송."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        print(
            "[알림 생략] TELEGRAM_BOT_TOKEN 또는 TELEGRAM_CHAT_ID 환경변수가 설정되지 않았습니다."
        )
        print("\n--- [터미널 미리보기] ---\n" + text)
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        response = requests.post(url, json=payload, timeout=(15, 30))
        response.raise_for_status()
    except requests.exceptions.RequestException:
        raise RuntimeError(
            "텔레그램 API 요청에 실패했습니다. 네트워크 연결과 Telegram 접근 가능 여부를 확인하세요."
        ) from None
    print("[성공] 텔레그램 알림을 전송했습니다.")


def main() -> None:
    signals: list[str] = []

    for code, name in WATCHLIST.items():
        try:
            result = check_ma20_support(code, name)
            if result:
                signals.append(result)
        except Exception as exc:
            print(f"[오류] {name}({code}) 조회 실패: {exc}")

    if signals:
        # if True:
        header = "🔔 <b>[스터디 관심종목] 20일선 지지 양봉 알림</b>\n\n"
        message = header + "\n\n".join(signals)
        send_telegram_message(message)
    else:
        print("오늘 20일선 지지 양봉 조건을 충족한 관심종목이 없습니다.")


if __name__ == "__main__":
    main()

