import os
import json
import shutil
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, IO
import uuid
import tempfile
import asyncio
from concurrent.futures import ThreadPoolExecutor
import stat
from threading import Lock
from asyncio import Lock as AsyncLock

# 로깅 설정
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class InterviewRecordingManager:
    def __init__(self):
        self.base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'interview_data'))
        self.interviews_dir = os.path.join(self.base_dir, 'interviews')
        self.executor = ThreadPoolExecutor(max_workers=4)
        self._open_files: Dict[str, IO[bytes]] = {}
        self._file_locks: Dict[str, Lock] = {}

        # 디렉토리 생성
        os.makedirs(self.interviews_dir, exist_ok=True)
        
    def _ensure_session_dir(self, session_id: str) -> str:
        """세션 디렉토리가 존재하는지 확인하고 없으면 생성합니다."""
        session_dir = os.path.join(self.interviews_dir, session_id)
        if not os.path.exists(session_dir):
            try:
                os.makedirs(session_dir, exist_ok=True)
                os.chmod(session_dir, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
                logger.info(f"세션 디렉토리 생성됨: {session_dir}")
            except OSError as e:
                if not os.path.isdir(session_dir):
                    logger.error(f"세션 디렉토리 생성 중 오류 발생 ({session_id}): {e}")
                    raise
        return session_dir

    def start_video_recording(self, session_id: str) -> bool:
        """비디오 녹화를 시작하고 파일을 엽니다."""
        try:
            session_dir = self._ensure_session_dir(session_id)
            video_path = os.path.join(session_dir, "video.webm")

            if session_id in self._open_files:
                logger.warning(f"Video file for session {session_id} is already open.")
                return True

            file_handle = open(video_path, "wb")
            self._open_files[session_id] = file_handle
            self._file_locks[session_id] = Lock()
            logger.info(f"Video recording started for session {session_id}. File opened: {video_path}")
            return True
        except Exception as e:
            logger.error(f"Error starting video recording for session {session_id}: {e}")
            return False

    async def save_video_chunk(self, session_id: str, chunk_data: bytes) -> bool:
        """수신된 비디오 청크를 열려있는 파일에 추가합니다."""
        if session_id not in self._open_files:
            logger.error(f"Video file not open for session {session_id}. Cannot save chunk.")
            return False

        if not chunk_data:
            logger.warning(f"Empty video chunk received for session {session_id}, skipping.")
            return True # 빈 청크는 오류가 아님

        file_handle = self._open_files[session_id]
        lock = self._file_locks[session_id]

        def _write_chunk():
            try:
                with lock:
                    file_handle.write(chunk_data)
                return True
            except Exception as e:
                logger.error(f"Error writing video chunk for session {session_id}: {e}")
                return False

        loop = asyncio.get_event_loop()
        success = await loop.run_in_executor(self.executor, _write_chunk)
        
        if success:
            logger.debug(f"Video chunk saved for session {session_id}, size: {len(chunk_data)}")
        
        return success

    def stop_video_recording(self, session_id: str):
        """비디오 녹화를 중지하고 파일을 닫습니다."""
        if session_id in self._open_files:
            file_handle = self._open_files.pop(session_id)
            lock = self._file_locks.pop(session_id)
            
            def _close_file():
                with lock:
                    file_handle.close()
            
            # 백그라운드에서 파일 닫기 실행
            loop = asyncio.get_event_loop()
            loop.run_in_executor(self.executor, _close_file)
            
            logger.info(f"Video recording stopped for session {session_id}. File closed.")
        else:
            logger.warning(f"No open video file to stop for session {session_id}.")
            
    async def save_audio_chunk(self, session_id: str, role: str, audio_data: bytes):
        """오디오 청크를 별도의 raw 파일로 저장합니다."""
        try:
            session_dir = self._ensure_session_dir(session_id)
            audio_dir = os.path.join(session_dir, "audio")
            os.makedirs(audio_dir, exist_ok=True)
            
            timestamp = datetime.now().isoformat()
            file_path = os.path.join(audio_dir, f"{role}_{timestamp}.raw")
            
            def _write_audio():
                with open(file_path, "wb") as f:
                    f.write(audio_data)

            await asyncio.get_event_loop().run_in_executor(
                self.executor, _write_audio
            )
            logger.debug(f"Audio chunk saved for session {session_id}, role: {role}, size: {len(audio_data)}")
            return True
        except Exception as e:
            logger.error(f"오디오 청크 저장 중 오류 발생 ({session_id}): {e}")
            return False

    async def save_metadata(self, session_id: str, metadata: dict):
        """세션 메타데이터를 저장합니다."""
        try:
            session_dir = self._ensure_session_dir(session_id)
            metadata_path = os.path.join(session_dir, "metadata.json")
            
            def _write_metadata():
                with open(metadata_path, "w", encoding="utf-8") as f:
                    json.dump(metadata, f, ensure_ascii=False, indent=2)
                    
            await asyncio.get_event_loop().run_in_executor(
                self.executor, _write_metadata
            )
            
            logger.info(f"Metadata saved for session {session_id}")
            return True
        except Exception as e:
            logger.error(f"메타데이터 저장 중 오류 발생: {e}")
            return False
            
    async def update_session_metadata(self, session_id: str, metadata: dict):
        """세션 메타데이터를 업데이트합니다."""
        try:
            session_dir = self._ensure_session_dir(session_id)
            metadata_path = os.path.join(session_dir, "metadata.json")
            
            def _update_metadata():
                with open(metadata_path, "r+", encoding="utf-8") as f:
                    try:
                        data = json.load(f)
                    except json.JSONDecodeError:
                        data = {}
                    data.update(metadata)
                    f.seek(0)
                    f.truncate()
                    json.dump(data, f, ensure_ascii=False, indent=2)

            await asyncio.get_event_loop().run_in_executor(
                self.executor, _update_metadata
            )
            return True
        except Exception as e:
            logger.error(f"메타데이터 업데이트 중 오류 발생: {e}")
            return False

    async def backup_session(self, session_id: str):
        """세션 데이터를 백업합니다."""
        backup_dir_name = datetime.now().strftime("%Y%m")
        backup_path = os.path.join(self.base_dir, 'backups', backup_dir_name, session_id)

        try:
            session_path = os.path.join(self.interviews_dir, session_id)

            if not os.path.exists(session_path):
                logger.error(f"Session directory not found for backup: {session_path}")
                return

            def _backup_files():
                # 세션 디렉토리 복사
                shutil.copytree(session_path, backup_path, dirs_exist_ok=True)
                logger.info(f"Session {session_id} backed up to {backup_path}")
            
            await asyncio.get_event_loop().run_in_executor(self.executor, _backup_files)
        
        except Exception as e:
            logger.error(f"세션 백업 중 오류 발생: {e}")

    def cleanup_temp_files(self, session_id: str):
        """세션과 관련된 임시 파일/디렉토리를 정리합니다."""
        # 이 메소드는 이제 비디오 청크 병합 방식이 변경되어 더 이상 필요하지 않습니다.
        # 비디오 녹화 중단 시 파일 핸들러만 잘 닫아주면 됩니다.
        logger.info(f"Temp file cleanup is no longer necessary for session {session_id} with the new recording method.")

class SessionManager:
    def __init__(self):
        self._sessions = {}
        self._lock = AsyncLock()
        self.recording_manager = InterviewRecordingManager()

    async def create_session(self) -> str:
        """새로운 세션을 생성하고 초기화합니다."""
        session_id = str(uuid.uuid4())
        async with self._lock:
            self._sessions[session_id] = {
                "id": session_id,
                "start_time": datetime.now(),
                "status": "active",
                "conversation": [],
                "video_chunk_count": 0,
                "last_activity": datetime.now()
            }
        logger.info(f"Session created: {session_id}")
        return session_id

    async def get_recording_manager(self) -> InterviewRecordingManager:
        return self.recording_manager
        
    async def update_session(self, session_id: str, **kwargs):
        """세션 정보를 업데이트합니다."""
        async with self._lock:
            if session_id in self._sessions:
                self._sessions[session_id].update(kwargs)
                self._sessions[session_id]["last_activity"] = datetime.now()
                return True
        return False

    async def get_session(self, session_id: str) -> Optional[dict]:
        """세션 정보를 가져옵니다."""
        async with self._lock:
            return self._sessions.get(session_id)

    async def is_active(self, session_id: str) -> bool:
        """세션이 활성 상태인지 확인합니다."""
        session = await self.get_session(session_id)
        return session is not None and session.get("status") == "active"

    async def get_all_active_sessions(self) -> list[str]:
        """모든 활성 세션의 ID 목록을 반환합니다."""
        async with self._lock:
            return [sid for sid, s in self._sessions.items() if s.get("status") == "active"]

    async def end_session(self, session_id: str):
        """세션을 종료하고 데이터를 저장 및 백업합니다."""
        logger.info(f"Attempting to end session: {session_id}")
        
        session = await self.get_session(session_id)
        if not session:
            logger.warning(f"Session {session_id} not found or already ended.")
            return

        async with self._lock:
            session['status'] = 'ended'
            session['end_time'] = datetime.now()

        # 메타데이터 저장
        metadata = {
            "session_id": session_id,
            "start_time": session["start_time"].isoformat(),
            "end_time": session["end_time"].isoformat(),
            "duration": (session["end_time"] - session["start_time"]).total_seconds()
        }
        await self.recording_manager.save_metadata(session_id, metadata)
        
        # 세션 데이터 백업
        await self.recording_manager.backup_session(session_id)
        
        # 임시 파일 정리
        self.recording_manager.cleanup_temp_files(session_id)

        # 메모리에서 세션 제거
        async with self._lock:
            if session_id in self._sessions:
                del self._sessions[session_id]
                logger.info(f"Session {session_id} removed from memory.")

        logger.info(f"Session {session_id} has been successfully ended and backed up.")

    async def save_conversation_data(self, session_id: str, role: str, content: str, metadata: Optional[dict] = None):
        """대화 내용을 메모리에만 추가합니다."""
        if not session_id:
            logger.error("No session ID provided for saving conversation data.")
            return

        async with self._lock:
            session = await self.get_session(session_id)
            if not session:
                logger.error(f"Session {session_id} not found for saving conversation data.")
                return

            new_entry = {
                "role": role,
                "content": content,
                "timestamp": datetime.now().isoformat()
            }
            if metadata:
                new_entry["metadata"] = metadata
            
            session["conversation"].append(new_entry)
            session["last_activity"] = datetime.now()
            logger.info(f"대화 내용이 메모리에 추가되었습니다. (세션: {session_id}, 역할: {role})")

    async def save_audio_data(self, session_id: str, role: str, audio_data: bytes, timestamp: str = None):
        """오디오 데이터를 파일로 저장합니다. (save_audio_chunk로 대체될 수 있음)"""
        if not timestamp:
            timestamp = datetime.now().isoformat()
            
        session_dir = self.recording_manager._ensure_session_dir(session_id)
        audio_dir = os.path.join(session_dir, "audio")
        os.makedirs(audio_dir, exist_ok=True)
        
        file_path = os.path.join(audio_dir, f"{role}_{timestamp}.raw")
        
        def _write_audio():
            with open(file_path, "wb") as f:
                f.write(audio_data)
        
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(self.recording_manager.executor, _write_audio)
