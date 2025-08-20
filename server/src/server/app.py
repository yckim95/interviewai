import os
import json
import base64
from typing import Dict, Any, Optional, List, AsyncGenerator
from dotenv import load_dotenv
from datetime import datetime, timedelta
import uuid
import uvicorn
import asyncio

# .env 파일 로드
load_dotenv()

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status, HTTPException
from contextlib import asynccontextmanager
from starlette.websockets import WebSocketState
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from langchain_openai_voice import OpenAIVoiceReactAgent
from server.prompt import INSTRUCTIONS
from server.tools import get_tools
from server.utils import SessionManager
from server.interview_state import InterviewState, InterviewPhase

from asyncio import Queue, CancelledError, create_task
import logging
import sys
import asyncio
from typing import AsyncGenerator

# 기본 로깅 설정
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],  # 콘솔 출력만 유지
)
logger = logging.getLogger(__name__)

# 시작 로그
logger.info("=== 새로운 서버 세션 시작 ===")

# OpenAI API 키 확인
if not os.getenv("OPENAI_API_KEY"):
    raise ValueError("OPENAI_API_KEY 환경 변수가 설정되지 않았습니다.")

# 정적 파일 마운트
static_path = os.path.join(os.path.dirname(__file__), "static")

# 전역 세션 관리자
session_manager = SessionManager()

# Lifespan 이벤트 핸들러
@asynccontextmanager
async def lifespan(app: FastAPI):
    # 시작업 이벤트
    logger.info("Application is starting up.")
    yield
    # 종료 이벤트
    logger.info("Application is shutting down.")
    active_sessions = await session_manager.get_all_active_sessions()
    for session_id in active_sessions:
        logger.info(f"Force-ending session {session_id} on shutdown.")
        await session_manager.end_session(session_id)

# FastAPI 앱 생성 - lifespan 적용
app = FastAPI(lifespan=lifespan)

# CORS 미들웨어 추가
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 서버의 static 디렉토리 마운트
app.mount("/static", StaticFiles(directory=static_path), name="server_static")

# 프로젝트 루트의 static 디렉토리 마운트
root_static_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(static_path)))), "static")
app.mount("/assets", StaticFiles(directory=root_static_path), name="root_static")


@app.get("/")
async def get_landing():
    """랜딩 페이지를 반환합니다."""
    landing_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(static_path)))), "static", "landing.html")
    return FileResponse(landing_path)

@app.get("/interview")
async def get_interview():
    """면접 페이지를 반환합니다."""
    return FileResponse(os.path.join(static_path, "index.html"))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """메인 웹소켓 엔드포인트 (음성 입출력 및 AI 에이전트 처리)"""
    session_id = None
    interview_state = None
    greeting_done = False
    try:
        session_id = await session_manager.create_session()
        interview_state = InterviewState()
        await websocket.accept()
        logger.info(f"Main WebSocket connected for session: {session_id}")
        await websocket.send_json({"type": "session_created", "session_id": session_id})

        tools = get_tools()
        # model="gpt-4o" 또는 원하는 모델로 설정
        agent = OpenAIVoiceReactAgent(
            tools=tools,
            instructions=INSTRUCTIONS,
            model="gpt-4o-mini-realtime-preview-2024-12-17",
        )

        input_queue = asyncio.Queue()
        output_queue = asyncio.Queue()
        # 모델로 전달할 컨트롤/텍스트 이벤트 큐 (시간 알림 등)
        control_queue = asyncio.Queue()
        last_user_message = None

        async def save_conversation_from_console(role: str, content: str):
            """대화 내용을 저장하고 로그로 기록하는 함수"""
            logger.info(
                f"[DEBUG] save_conversation_from_console 호출됨. 역할: {role}, 내용: '{content}'"
            )
            try:
                content = content.strip()
                if content:
                    # model: 응답에서 따옴표 제거
                    if role == "assistant":
                        content = content.strip('"')

                    logger.info(f"[DEBUG] 저장할 내용 (처리 후): '{content}'")
                    # 1. 대화 내용을 메모리에 저장
                    await session_manager.save_conversation_data(
                        session_id, role, content
                    )

                    # 2. 텍스트 파일에 대화 내용 실시간 기록
                    try:
                        session_dir = (
                            session_manager.recording_manager._ensure_session_dir(
                                session_id
                            )
                        )
                        log_file_path = os.path.join(session_dir, "conversation.log")
                        log_message = f"[{datetime.now().isoformat()}] {role.upper()}: {content}\n"

                        def write_log_sync():
                            with open(log_file_path, "a", encoding="utf-8") as f:
                                f.write(log_message)

                        await asyncio.get_event_loop().run_in_executor(
                            None, write_log_sync
                        )
                        logger.info(
                            f"대화 내용이 '{log_file_path}' 파일에 기록되었습니다."
                        )
                    except Exception as e:
                        logger.error(f"텍스트 로그 파일 작성 중 오류 발생: {e}")

            except Exception as e:
                logger.error(f"대화 저장 중 오류 발생: {e}")
                logger.exception("상세 오류 정보:")

        async def input_stream() -> AsyncGenerator[str, None]:
            """오디오 입력과 컨트롤 이벤트(시간 알림 등)를 모델로 스트리밍합니다."""
            audio_task = None
            control_task = None
            try:
                while True:
                    if audio_task is None:
                        audio_task = asyncio.create_task(input_queue.get())
                    if control_task is None:
                        control_task = asyncio.create_task(control_queue.get())

                    done, pending = await asyncio.wait(
                        {audio_task, control_task}, return_when=asyncio.FIRST_COMPLETED
                    )

                    if audio_task in done:
                        data = audio_task.result()
                        audio_task = None
                        if data is None:
                            break
                        encoded_data = base64.b64encode(data).decode("utf-8")
                        yield json.dumps(
                            {"type": "input_audio_buffer.append", "audio": encoded_data}
                        )

                    if control_task in done:
                        control_event = control_task.result()
                        control_task = None
                        if control_event is None:
                            continue
                        # control_event는 이미 올바른 형태의 dict여야 함
                        yield json.dumps(control_event)
            finally:
                # 면접이 아직 진행 중이고 정상적인 오디오 데이터가 있을 때만 커밋
                try:
                    # 면접 종료 상태가 아닐 때만 오디오 버퍼 커밋 시도
                    if hasattr(interview_state, 'current_phase') and interview_state.current_phase != InterviewPhase.SUMMARY:
                        yield json.dumps({"type": "input_audio_buffer.commit"})
                        logger.info("[AUDIO] 오디오 버퍼 커밋 시도")
                    else:
                        logger.info("[AUDIO] 면접 종료로 인해 오디오 버퍼 커밋 건너뜀")
                except Exception as e:
                    logger.warning(f"[AUDIO] 오디오 버퍼 커밋 실패 (정상적인 경우일 수 있음): {e}")
                    pass

        async def send_output_chunk(data: str) -> None:
            """에이전트의 출력을 클라이언트로 전송하기 위해 큐에 넣습니다."""
            await output_queue.put(data)

        # 코루틴 간 공유 상태 (질문 직후 그레이스 타임 등)
        shared_state: Dict[str, Optional[datetime]] = {
            "question_grace_until": None,
            "answer_started_at": None,
            "time_check_task": None,
            "time_checked": None,
        }

        async def cancel_time_check_task():
            task = shared_state.get("time_check_task")
            if task and not task.done():
                task.cancel()
            shared_state["time_check_task"] = None
            shared_state["time_checked"] = None
            shared_state["answer_started_at"] = None

        async def handle_timer_event(event_type: str):
            """타이머 이벤트를 처리합니다."""
            if event_type == "timer.time_check":
                # 90초 경과 시에만 답변 정리 요청
                if interview_state.is_answering and not interview_state.current_answer_complete:
                    await control_queue.put({
                        "type": "input_text",
                        "text": "[시스템] 90초가 경과했습니다. 답변이 완료되면 자연스럽게 마무리를 유도하세요."
                    })
                    print("[TIMER] 90초 경과 - 답변 정리 요청")
            
        async def send_periodic_status():
            """주기적으로 상태를 체크하고 타이머 이벤트를 전송합니다."""
            while True:
                if interview_state.phase_start_time:
                    status = interview_state.get_question_status()
                    
                    # 상태 로깅
                    print(f"[STATE] 현재 단계: {status['current_phase']}, "
                          f"질문: {status['step']}/{status['total_questions']}, "
                          f"경과: {int(status['phase_elapsed_time'])}초, "
                          f"남은 시간: {status['phase_remaining_time']}초")
                    
                    # 클라이언트에 타이머 상태 전송
                    await websocket.send_json({
                        "type": "timer.status",
                        "phase": status["current_phase"],
                        "elapsed": status["phase_elapsed_time"],
                        "remaining": status["phase_remaining_time"]
                    })
                    
                    # 시간 제한 도달 시 이벤트 처리
                    if status["phase_time_expired"]:
                        if interview_state.current_phase == InterviewPhase.ANSWER:
                            # 답변 시간 종료
                            if not interview_state.current_answer_complete:
                                interview_state.start_summary()
                                await control_queue.put({
                                    "type": "input_text",
                                    "text": "[시스템] 답변 시간이 종료되었습니다. 답변을 정리해 주세요."
                                })
                        elif interview_state.current_phase == InterviewPhase.SUMMARY:
                            # 정리 시간 종료
                            if not interview_state.current_answer_complete:
                                interview_state.current_answer_complete = True
                                await control_queue.put({
                                    "type": "input_text",
                                    "text": "[시스템] 정리 시간이 종료되었습니다. 다음 질문으로 진행하겠습니다."
                                })
                
                await asyncio.sleep(1)  # 1초마다 상태 체크

        async def schedule_time_check():
            """정확히 90초 후 time_check를 모델과 클라이언트에 알림"""

            async def _runner():
                try:
                    started_at: Optional[datetime] = shared_state.get(
                        "answer_started_at"
                    )
                    if not started_at:
                        print("[TIMER] No answer start time found, skipping time check")
                        return

                    delay = 90 - (datetime.now() - started_at).total_seconds()
                    print(f"[TIMER] Scheduling time check in {delay:.2f} seconds")

                    if delay > 0:
                        await asyncio.sleep(delay)

                    if interview_state.is_answering and not shared_state.get(
                        "time_checked"
                    ):
                        shared_state["time_checked"] = True
                        elapsed = (datetime.now() - started_at).total_seconds()
                        print(
                            f"[TIMER] 90-second mark reached. Actual elapsed: {elapsed:.2f} seconds"
                        )

                        await websocket.send_json({"type": "timer.time_check"})
                        interview_state.time_check_received = True

                        await control_queue.put(
                            {
                                "type": "input_text",
                                "text": f"""[시스템] 정확히 90초가 경과했습니다. 절대적인 규칙을 따르세요:

1. 현재 진행 중인 답변이 있다면:
   - 완전히 끝날 때까지 절대 개입하지 마세요
   - 침묵이 있어도 기다리세요
   - 어떤 맥락에서도 방해하지 마세요

2. 답변이 완전히 끝난 것이 100% 확실할 때만:
   - 정확히 다음 문구만 사용하세요:
     '충분히 생각하신 것 같은데... 혹시 답변을 정리해 주실 수 있을까요?'
   - 이 문구를 변형하거나 다른 말을 추가하지 마세요

3. 답변 연장/계속 요청 시:
   - 정확히 다음 문구만 사용하세요:
     '네, 물론입니다. 천천히 말씀해 주세요...'
   - 이 문구를 변형하거나 다른 말을 추가하지 마세요

4. 절대 금지 사항:
   - 위의 두 문구 외 다른 말 사용
   - 재촉이나 개입
   - 이해/공감 표현
   - 추가 질문이나 설명 요청
   - 어떠한 형태의 피드백이나 반응"""
                            }
                        )
                        print("[TIMER] Time check signals sent to client and LLM")
                    else:
                        print(
                            f"[TIMER] Time check skipped - answering: {interview_state.is_answering}, already checked: {shared_state.get('time_checked')}"
                        )

                except asyncio.CancelledError:
                    print("[TIMER] Time check task cancelled")
                    pass
                except Exception as e:
                    print(f"[TIMER] Error in time check: {e}")

            task = asyncio.create_task(_runner())
            shared_state["time_check_task"] = task

        async def handle_input():
            """클라이언트로부터 메시지를 받아 타입에 따라 처리합니다."""
            nonlocal last_user_message, interview_state, interview_started
            silence_start_time = None
            last_speech_time = None

            async def check_and_send_time_alerts():
                """시간 경과에 따른 알림을 처리합니다."""
                if interview_state.is_answering:
                    elapsed_time = interview_state.get_elapsed_time()
                    # 90초 경과 시 시간 초과 알림만 전송 (중간 경고 제거)
                    if elapsed_time >= 90:
                        time_exceeded = {
                            "type": "time_info",
                            "step": interview_state.current_step,
                            "elapsed_time": elapsed_time,
                            "message": "사용자의 답변이 90초를 초과했습니다. 자연스러운 마무리가 필요합니다.",
                        }
                        await output_queue.put(json.dumps(time_exceeded))

            async def handle_silence():
                """침묵 시간을 감지하고 처리합니다."""
                nonlocal silence_start_time, last_speech_time
                if silence_start_time and last_speech_time:
                    # 질문 직후 그레이스 타임 동안은 침묵을 무시
                    if (
                        shared_state.get("question_grace_until")
                        and datetime.now() < shared_state["question_grace_until"]
                    ):
                        return
                    silence_duration = (
                        datetime.now() - silence_start_time
                    ).total_seconds()
                    # 침묵이 길더라도 최소 90초 전에는 답변을 끝내지 않음
                    if silence_duration >= 7.0:
                        # 답변 종료는 90초 경과 이후 모델/사용자의 동의 흐름에서 처리
                        pass

            try:
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.receive":
                        data = message.get("bytes")
                        if data:
                            await input_queue.put(data)
                        else:
                            text_data = message.get("text", "")
                            if text_data:
                                try:
                                    event = json.loads(text_data)
                                    event_type = event.get("type")
                                    
                                    # 면접 시작 트리거 처리
                                    if event_type == "interview_start_trigger":
                                        interview_started = True
                                        logger.info("[GREETING] 면접 시작 트리거 수신됨")
                                        continue

                                    # 새로운 질문 시작 감지
                                    if event_type == "conversation.item.agent_response.text_delta":
                                        text = event.get("text", "")
                                        
                                        # 면접 종료 시도 감지
                                        if "이상으로" in text or "모든 질문이 끝났습니다" in text or "면접을 마치" in text:
                                            # 모든 질문이 완료되었는지 확인
                                            if not interview_state.is_interview_complete():
                                                # 현재 답변이 진행 중인지 확인
                                                if interview_state.is_answering:
                                                    print("[ERROR] 면접 종료 시도 차단: 현재 답변이 진행 중")
                                                    await control_queue.put({
                                                        "type": "input_text",
                                                        "text": "[시스템] 현재 답변이 진행 중입니다. 답변이 완료될 때까지 기다려주세요."
                                                    })
                                                    send_allowed = False
                                                    continue

                                                # 현재 답변이 완료되지 않았는지 확인
                                                if not interview_state.current_answer_complete:
                                                    print("[ERROR] 면접 종료 시도 차단: 현재 답변이 완료되지 않음")
                                                    await control_queue.put({
                                                        "type": "input_text",
                                                        "text": "[시스템] 현재 답변이 완료되지 않았습니다. 답변을 완료해주세요."
                                                    })
                                                    send_allowed = False
                                                    continue

                                                # 남은 질문이 있는지 확인
                                                remaining = interview_state.total_questions - interview_state.questions_completed
                                                if remaining > 0:
                                                    print(f"[ERROR] 면접 종료 시도 차단: 아직 {remaining}개 질문이 남아있음")
                                                    
                                                    # 현재 진행 상황 확인
                                                    current_status = (
                                                        f"- 총 질문 수: {interview_state.total_questions}\n"
                                                        f"- 완료된 질문: {interview_state.questions_completed}\n"
                                                        f"- 현재 단계: {interview_state.current_step}\n"
                                                        f"- 답변 진행중: {'예' if interview_state.is_answering else '아니오'}\n"
                                                        f"- 현재 답변 완료: {'예' if interview_state.current_answer_complete else '아니오'}"
                                                    )
                                                    
                                                    await control_queue.put({
                                                        "type": "input_text",
                                                        "text": f"""[시스템] 경고: 아직 면접을 종료할 수 없습니다.

현재 상태:
{current_status}

아직 {remaining}개의 질문이 남아있습니다. 다음 질문으로 진행해주세요."""
                                                    })
                                                    send_allowed = False
                                                    continue
                                            
                                        # 답변 정리 요청 처리 (90초 타이머 이벤트에서만 허용)
                                        if any(keyword in text for keyword in ["답변을 정리", "마무리", "정리해 주"]):
                                            if not hasattr(interview_state, 'time_check_received') or not interview_state.time_check_received:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 아직 답변 정리를 요청할 수 없습니다. 90초 타이머가 끝날 때까지 기다려주세요."
                                                })
                                                send_allowed = False
                                                continue
                                            
                                            # 90초 경과 후에만 답변 완료 처리
                                            interview_state.current_answer_complete = True
                                            print("[STATE] 답변 완료 표시 (90초 경과)")
                                            
                                        # 다음 질문 진행 처리
                                        if "다음 질문" in text:
                                            if not interview_state.current_answer_complete:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 현재 답변이 아직 완료되지 않았습니다. 답변 완료 후 다음 질문으로 진행하세요."
                                                })
                                                send_allowed = False
                                                continue
                                            
                                            if interview_state.can_proceed_to_next_question():
                                                interview_state.stop_answer()
                                                print(f"[STATE] 답변 완료 - 다음 질문 진행 가능 (완료: {interview_state.questions_completed}/{interview_state.total_questions})")
                                            else:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 아직 다음 질문으로 넘어갈 수 없습니다. 현재 답변을 완료해주세요."
                                                })
                                                send_allowed = False
                                                continue

                                        # 새로운 질문 시작 감지
                                        if "번째 질문입니다" in text:
                                            # 이전 답변이 완료되지 않았다면 경고
                                            if interview_state.is_answering:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 경고: 현재 답변이 아직 진행 중입니다. 답변이 완료될 때까지 기다리세요."
                                                })
                                                continue
                                            
                                            # 현재 스텝 번호 추출 및 업데이트
                                            next_step = interview_state.current_step + 1
                                            if next_step <= interview_state.total_questions:
                                                # 타이머 초기화
                                                await cancel_time_check_task()
                                                try:
                                                    await websocket.send_json({"type": "timer.stop"})
                                                except Exception:
                                                    pass
                                                
                                                # 다음 질문 시작
                                                interview_state.start_question(next_step)
                                                print(f"[STATE] 다음 질문({next_step}) 진행")
                                                
                                                # 타이머 초기화 및 시작
                                                start_time = datetime.now()
                                                start_time_iso = start_time.isoformat()
                                                shared_state["answer_started_at"] = start_time
                                                
                                                # 타이머 시작 알림
                                                await websocket.send_json({
                                                    "type": "timer.start",
                                                    "phase": "ANSWER",
                                                    "time_limit": interview_state.ANSWER_TIME_LIMIT,
                                                    "started_at": start_time_iso
                                                })
                                                print(f"[TIMER] 다음 질문 타이머 시작 - 시작 시간: {start_time_iso}")
                                                print(f"[TIMER] 답변 타이머 시작 (제한시간: {interview_state.ANSWER_TIME_LIMIT}초)")
                                            else:
                                                print(f"[ERROR] 잘못된 질문 단계 시도: {next_step}")
                                                continue

                                    # 타이머 이벤트 처리
                                    elif event_type == "timer.phase_change":
                                        phase = event.get("phase")
                                        if phase == "summary":
                                            # 답변 정리 단계로 전환
                                            if interview_state.can_start_summary():
                                                interview_state.start_summary()
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 답변 시간이 종료되었습니다. 답변을 정리해 주세요."
                                                })
                                        elif phase == "next_question":
                                            # 다음 질문으로 전환
                                            if interview_state.can_proceed_to_next_question():
                                                interview_state.stop_answer()
                                                next_step = interview_state.current_step + 1
                                                if next_step <= interview_state.total_questions:
                                                    # 타이머 초기화
                                                    await cancel_time_check_task()
                                                    try:
                                                        await websocket.send_json({"type": "timer.stop"})
                                                    except Exception:
                                                        pass
                                                    
                                                    # 다음 질문 시작
                                                    interview_state.start_question(next_step)
                                                    print(f"[STATE] 다음 질문({next_step}) 진행")
                                                    
                                                    # 타이머 시작 알림
                                                    await websocket.send_json({
                                                        "type": "timer.start",
                                                        "phase": "ANSWER",
                                                        "time_limit": interview_state.ANSWER_TIME_LIMIT
                                                    })
                                                    print(f"[TIMER] 답변 타이머 시작 (제한시간: {interview_state.ANSWER_TIME_LIMIT}초)")
                                                else:
                                                    print("[STATE] 모든 질문 완료")
                                            else:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 아직 현재 답변이 완료되지 않았습니다."
                                                })
                                        
                                    # 음성 인식 시작
                                    elif event_type == "conversation.item.input_audio_transcription.start":
                                        if not interview_state.is_answering:
                                            interview_state.start_answer()
                                            await websocket.send_json({"type": "timer.start", "phase": "ANSWER", "time_limit": interview_state.ANSWER_TIME_LIMIT})
                                            # 클라이언트에 타이머 시작 알림
                                            start_time = datetime.now()
                                            start_time_iso = start_time.isoformat()
                                            shared_state["answer_started_at"] = start_time
                                            timer_event = {
                                                "type": "timer.start",
                                                "phase": "ANSWER",
                                                "time_limit": interview_state.ANSWER_TIME_LIMIT,
                                                "started_at": start_time_iso
                                            }
                                            await websocket.send_json(timer_event)
                                            print(f"[TIMER] 답변 타이머 시작 이벤트 전송: {timer_event}")
                                            print(f"[TIMER] 답변 타이머 시작 (제한시간: {interview_state.ANSWER_TIME_LIMIT}초)")
                                        last_speech_time = datetime.now()
                                        silence_start_time = None
                                        
                                        # 답변 시작 시 타이머 초기화
                                        if not shared_state.get("answer_started_at"):
                                            shared_state["answer_started_at"] = datetime.now()
                                            start_time_iso = shared_state["answer_started_at"].isoformat()
                                            print(f"[TIMER] Answer started at: {start_time_iso}")
                                            
                                            # 타이머 상태 초기화
                                            if hasattr(interview_state, 'time_check_received'):
                                                delattr(interview_state, 'time_check_received')
                                            
                                            # 클라이언트에 타이머 시작 알림
                                            await websocket.send_json({
                                                "type": "timer.start",
                                                "limit": 90,
                                                "started_at": start_time_iso,
                                            })
                                            print("[TIMER] Sent timer.start to client")

                                    # 음성 인식 중간 결과
                                    elif (
                                        event_type
                                        == "conversation.item.input_audio_transcription.interim"
                                    ):
                                        last_speech_time = datetime.now()
                                        silence_start_time = None

                                    # 음성 인식 최종 결과
                                    elif (
                                        event_type
                                        == "conversation.item.input_audio_transcription.final"
                                    ):
                                        user_message = event.get("text", "").strip()
                                        # 준비 완료 응답 감지
                                        if "준비됐습니다" in user_message or "준비되었습니다" in user_message:
                                            # 타이머 초기화
                                            await cancel_time_check_task()
                                            try:
                                                await websocket.send_json({"type": "timer.stop"})
                                            except Exception:
                                                pass

                                            # 첫 번째 질문 시작 준비
                                            interview_state.start_question(1)
                                            logger.info("[STATE] 첫 번째 질문 시작")

                                            # 첫 번째 질문 전송
                                            await control_queue.put({
                                                "type": "response.create",
                                                "response": {
                                                    "messages": [{
                                                        "role": "assistant",
                                                        "content": "첫 번째 질문입니다... 활발한 커뮤니케이션과 팀워크가 중요한 상황에서... 어떻게 문제를 해결하고... 협업을 이끌었나요?"
                                                    }]
                                                }
                                            })
                                            logger.info("[INTERVIEW] 면접자 준비 완료 응답 감지 - 첫 질문 시작")
                                        
                                        # (제거) 클라이언트의 시간 신호를 모델 입력으로 취급하지 않음. 서버가 단일 소스
                                        if (
                                            user_message
                                            and user_message != last_user_message
                                        ):
                                            last_speech_time = datetime.now()
                                            await check_and_send_time_alerts()
                                            await save_conversation_from_console(
                                                "user", user_message
                                            )
                                            last_user_message = user_message
                                            silence_start_time = datetime.now()

                                    # 클라이언트에서 직접 전달한 시간 정보(time_info) 처리 → 모델에 텍스트로 주입
                                    # (제거) 클라이언트 time_info는 더 이상 사용하지 않음. 서버가 직접 주입

                                    # 답변 완료 여부 확인
                                    if event_type == "conversation.item.agent_response.text_delta":
                                        text = event.get("text", "")
                                        
                                        # 답변 완료 및 다음 질문 진행 처리
                                        if "다음 질문" in text or "다음으로 넘어가" in text:
                                            # 현재 답변이 완료되지 않았다면
                                            if not interview_state.current_answer_complete:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 현재 답변이 완료되지 않았습니다. 답변이 끝날 때까지 기다려주세요."
                                                })
                                                send_allowed = False
                                                continue
                                            
                                            # 다음 질문으로 넘어갈 수 있는지 확인
                                            if interview_state.can_proceed_to_next_question():
                                                interview_state.stop_answer()
                                                print(f"[STATE] 답변 완료 - 다음 질문 진행 가능 (완료: {interview_state.questions_completed}/{interview_state.total_questions})")
                                            else:
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 아직 다음 질문으로 넘어갈 수 없습니다. 현재 답변을 완료해주세요."
                                                })
                                                send_allowed = False
                                                continue
                                        
                                        # 답변 정리 요청 처리 (90초 타이머 이벤트에서만 허용)
                                        if any(keyword in text for keyword in ["답변을 정리", "마무리", "정리해 주"]):
                                            if not hasattr(interview_state, 'time_check_received'):
                                                await control_queue.put({
                                                    "type": "input_text",
                                                    "text": "[시스템] 아직 답변 정리를 요청할 수 없습니다. 타이머가 끝날 때까지 기다려주세요."
                                                })
                                                send_allowed = False
                                                continue
                                            
                                            # 90초 경과 후에만 답변 완료 처리
                                            interview_state.current_answer_complete = True
                                            print("[STATE] 답변 완료 표시 (90초 경과)")

                                    # 침묵 감지 및 처리
                                    await handle_silence()
                                except json.JSONDecodeError:
                                    logger.warning(
                                        f"Could not decode JSON from client: {text_data}"
                                    )
                                except Exception as e:
                                    logger.error(
                                        f"Error processing text from client: {e}"
                                    )

                    elif message["type"] == "websocket.disconnect":
                        break
            except WebSocketDisconnect:
                logger.info("Client disconnected from input.")
            finally:
                await input_queue.put(None)

        async def handle_output():
            """출력 큐의 데이터를 클라이언트로 전송합니다."""
            current_model_message = ""
            try:
                while True:
                    data = await output_queue.get()
                    if data is None:
                        break

                    send_allowed = True
                    try:
                        event = json.loads(data)
                        event_type = event.get("type")

                        # 답변 진행 중일 때 AI의 모든 출력 관리
                        if (
                            interview_state is not None
                            and interview_state.is_answering
                        ):
                            elapsed_time = interview_state.get_elapsed_time()
                            
                            # AI 관련 이벤트 체크 (모든 종류의 AI 출력)
                            is_ai_event = (
                                # 텍스트 응답 관련
                                event_type.startswith("conversation.item.agent_response") or
                                event_type.startswith("conversation.item.assistant") or
                                # 오디오 응답 관련
                                event_type.startswith("response.audio") or
                                event_type.startswith("response.output") or
                                # 기타 AI 응답 관련
                                (event_type == "response.output_item.completed" and
                                 event.get("item_type") in ["assistant", "agent_response"]) or
                                # 추가 응답 관련
                                event_type.startswith("response.create") or
                                event_type.startswith("response.message")
                            )
                            
                            if is_ai_event:
                                # 90초 이전에는 모든 AI 출력 차단
                                if elapsed_time < 90:
                                    logger.info(f"[BLOCK] AI 출력 차단 (경과 시간: {elapsed_time}초) - 이벤트: {event_type}")
                                    send_allowed = False
                                    continue
                                
                                # 90초 이후에는 정해진 마무리 멘트만 허용
                                elif event_type == "conversation.item.agent_response.text_delta":
                                    text_delta = event.get("text", "").strip()
                                    if text_delta:  # 빈 텍스트가 아닐 때만 검사
                                        allowed_responses = [
                                            "답변을 정리해 주실 수 있을까요?",
                                            "네, 충분히 말씀해 주셨습니다. 다음 질문으로 넘어가도 될까요?"
                                        ]
                                        
                                        # 허용된 응답이 아니면 차단
                                        if not any(response in text_delta for response in allowed_responses):
                                            logger.info(f"[BLOCK] 허용되지 않은 응답 차단 (경과 시간: {elapsed_time}초) - 텍스트: {text_delta}")
                                            send_allowed = False
                                            continue
                                        else:
                                            # 허용된 응답일 경우 로깅
                                            logger.info(f"[ALLOW] 허용된 응답 통과 (경과 시간: {elapsed_time}초) - 텍스트: {text_delta}")
                                
                                # 90초 이후 오디오 응답은 허용된 텍스트에 대해서만
                                elif elapsed_time >= 90 and event_type.startswith("response.audio"):
                                    if not hasattr(interview_state, 'last_allowed_response'):
                                        send_allowed = False
                                        continue

                        # 모델의 응답 텍스트 조각을 합칩니다.
                        if event_type == "conversation.item.agent_response.text_delta":
                            if send_allowed:
                                # 누적은 실제로 보낸 텍스트만
                                text_delta = event.get("text", "")
                                current_model_message += text_delta

                        # 모델 응답이 끝나면 전체 메시지를 저장합니다.
                        elif (
                            event_type == "response.output_item.completed"
                            and event.get("item_type") == "agent_response"
                        ):
                            final_message = current_model_message.strip()
                            if final_message:
                                await save_conversation_from_console(
                                    "assistant", final_message
                                )

                                # [FIX] 클라이언트에 전체 스크립트 전송
                                transcript_event = {
                                    "type": "response.audio_transcript.done",
                                    "transcript": final_message,
                                }
                                await websocket.send_json(transcript_event)
                                logger.info(
                                    f"클라이언트로 전체 응답 전송: {final_message}"
                                )

                                # 인사말 완료 후 첫 질문 자동 시작
                                if interview_state.current_phase == InterviewPhase.GREETING and not greeting_done:
                                    # 디버깅을 위한 상태 로깅
                                    logger.info(f"[DEBUG] 현재 메시지: {final_message}")
                                    logger.info(f"[DEBUG] 현재 단계: {interview_state.current_phase}")
                                    
                                    # 인사말이 끝났는지 확인 (더 유연한 조건)
                                    greeting_end_markers = [
                                        "시작하겠습니다",
                                        "면접을 시작",
                                        "시작해 보겠습니다",
                                        "시작해보겠습니다",
                                        "시작할까요",
                                        "시작하도록 하겠습니다",
                                        "시작하도록",
                                        "시작해볼까요",
                                        "시작할게요"
                                    ]
                                    
                                    # 각 마커에 대해 검사 결과 로깅
                                    for marker in greeting_end_markers:
                                        if marker in final_message:
                                            logger.info(f"[DEBUG] 인사말 종료 마커 발견: {marker}")
                                    
                                    if any(marker in final_message for marker in greeting_end_markers):
                                        greeting_done = True
                                        logger.info("[AUTO] 인사말 완료 감지 - 첫 질문 시작 준비")
                                        
                                        # 인사말 음성이 완전히 끝날 때까지 대기
                                        logger.info("[AUTO] 인사말 음성 완료 대기")
                                        await asyncio.sleep(2.0)
                                        
                                        # 첫 번째 질문 시작 준비
                                        logger.info("[AUTO] 첫 질문 시작 준비")
                                        
                                        # 상태 변경 전에 타이머 초기화
                                        await cancel_time_check_task()
                                        try:
                                            await websocket.send_json({"type": "timer.stop"})
                                        except Exception:
                                            pass
                                        
                                        # 이제 상태를 변경하고 질문 시작
                                        interview_state.start_question(1)
                                        logger.info(f"[STATE] 인사말 완료 후 질문 1/{interview_state.total_questions} 단계로 전환")
                                        
                                        # 준비 여부 확인 요청
                                        await control_queue.put({
                                            "type": "response.create",
                                            "response": {
                                                "messages": [{
                                                    "role": "assistant",
                                                    "content": "준비가 되시면 '네, 준비됐습니다'라고 말씀해 주세요."
                                                }]
                                            }
                                        })

                                # 질문 직후에는 2초 그레이스 타임 부여 (조기 개입 방지)
                                if any(
                                    tok in final_message
                                    for tok in [
                                        "질문입니다",
                                        "질문 드리겠습니다",
                                        "다음 질문",
                                    ]
                                ):
                                    shared_state["question_grace_until"] = (
                                        datetime.now() + timedelta(seconds=2)
                                    )

                            current_model_message = ""  # 다음 메시지를 위해 초기화

                    except json.JSONDecodeError:
                        # JSON이 아니면 무조건 전송
                        send_allowed = True
                    except Exception as e:
                        logger.error(
                            f"Error processing data from agent (pre-send): {e}"
                        )

                    if websocket.client_state == WebSocketState.CONNECTED:
                        if send_allowed:
                            await websocket.send_text(data)
                    else:
                        logger.warning(
                            "WebSocket is not connected. Skipping sending data."
                        )
                        break

            except WebSocketDisconnect:
                logger.info("Client disconnected from output.")
            except Exception as e:
                logger.error(f"Error in handle_output: {e}", exc_info=True)

        # 면접 시작 플래그
        interview_started = False
        
        # 면접 시작 시 즉시 AI가 인사말을 하도록 초기 이벤트 주입
        async def start_interview_greeting():
            """면접 시작 시 AI가 즉시 인사말을 하도록 초기 트리거 이벤트를 보냅니다."""
            nonlocal interview_started
            while not interview_started:
                await asyncio.sleep(0.1)  # 시작 신호를 기다림
            
            await asyncio.sleep(0.1)  # 연결 안정화를 위한 대기
            # 텍스트 입력으로 첫 응답 트리거 (빈 버퍼 문제 해결)
            await control_queue.put({
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user", 
                    "content": [{"type": "input_text", "text": "안녕하세요, 면접을 시작하겠습니다."}]
                }
            })
            # 응답 생성 요청
            await control_queue.put({
                "type": "response.create",
                "response": {}
            })
            logger.info("[GREETING] 면접 시작 인사말 트리거 이벤트 전송됨")

        # Create tasks for input, output, agent, and status updates
        input_handler_task = asyncio.create_task(handle_input())
        output_handler_task = asyncio.create_task(handle_output())
        status_task = asyncio.create_task(send_periodic_status())
        greeting_task = asyncio.create_task(start_interview_greeting())
        agent_task = asyncio.create_task(
            agent.aconnect(session_id, input_stream(), send_output_chunk)
        )

        # Wait for all tasks to complete
        await asyncio.gather(
            input_handler_task, output_handler_task, status_task, greeting_task, agent_task
        )

    except WebSocketDisconnect:
        logger.info(f"Main WebSocket disconnected for session: {session_id}")
    except Exception as e:
        logger.error(
            f"Error in main WebSocket for session {session_id}: {e}", exc_info=True
        )
    finally:
        if session_id:
            logger.info(f"Main connection for session {session_id} is closing.")
            # 세션 종료 로직은 /end_session 엔드포인트에서 처리
        # In case the websocket is still open, close it.
        if websocket.client_state != WebSocketState.DISCONNECTED:
            await websocket.close()


@app.websocket("/video_ws")
async def video_websocket_endpoint(websocket: WebSocket):
    """비디오 스트리밍 웹소켓 엔드포인트"""
    await websocket.accept()
    session_id = None
    recording_manager = await session_manager.get_recording_manager()

    try:
        # 첫 번째 메시지로 세션 ID를 받음
        message = await websocket.receive_text()
        try:
            data = json.loads(message)
            session_id = data.get("session_id")
        except json.JSONDecodeError:
            logger.error("Invalid JSON received for session ID")
            await websocket.close(
                code=status.WS_1003_UNSUPPORTED_DATA, reason="Invalid JSON format"
            )
            return

        if not session_id or not await session_manager.is_active(session_id):
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Invalid or inactive session ID",
            )
            return

        logger.info(f"Video WebSocket connected for session: {session_id}")

        # 비디오 녹화 시작 (파일 열기)
        if not recording_manager.start_video_recording(session_id):
            await websocket.close(
                code=status.WS_1011_INTERNAL_ERROR,
                reason="Failed to start video recording",
            )
            return

        while True:
            # 비디오 청크를 바이트로 수신
            video_chunk = await websocket.receive_bytes()
            if video_chunk:
                # 비디오 청크 저장
                await recording_manager.save_video_chunk(session_id, video_chunk)

    except WebSocketDisconnect:
        logger.info(f"Video WebSocket disconnected for session: {session_id}")
    except Exception as e:
        logger.error(
            f"Error in video WebSocket for session {session_id}: {e}", exc_info=True
        )
    finally:
        if session_id:
            logger.info(f"Closing video stream for session {session_id}")
            # 비디오 녹화 중지 (파일 닫기)
            recording_manager.stop_video_recording(session_id)


@app.post("/end_session/{session_id}")
async def end_session_endpoint(session_id: str):
    """세션을 종료하고 모든 데이터를 저장 및 백업합니다."""
    if not await session_manager.is_active(session_id):
        raise HTTPException(
            status_code=404, detail="Session not found or already ended"
        )

    await session_manager.end_session(session_id)
    return {"message": f"Session {session_id} ended and data saved."}


@app.get("/video/{session_id}")
async def get_video(session_id: str):
    """저장된 비디오 파일을 반환합니다."""
    recording_manager = await session_manager.get_recording_manager()
    session_dir = os.path.join(recording_manager.interviews_dir, session_id)
    video_path = os.path.join(session_dir, "video.webm")

    if os.path.exists(video_path):
        return FileResponse(
            video_path,
            media_type="video/webm",
            headers={
                "Content-Disposition": f"attachment; filename=video_{session_id}.webm"
            },
        )
    else:
        raise HTTPException(status_code=404, detail="Video not found")


@app.get("/video-player")
async def video_player():
    """비디오 플레이어 HTML 페이지를 반환합니다."""
    return FileResponse(os.path.join(static_path, "video-player.html"))


if __name__ == "__main__":
    uvicorn.run("app:app", host="0.0.0.0", port=3000, reload=True)
