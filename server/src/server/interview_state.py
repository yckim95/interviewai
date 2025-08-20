from datetime import datetime
from typing import Optional, Dict
import logging

logger = logging.getLogger(__name__)


from enum import Enum

class InterviewPhase(Enum):
    GREETING = "greeting"
    QUESTION = "question"
    ANSWER = "answer"
    SUMMARY = "summary"
    TRANSITION = "transition"

class InterviewState:
    def __init__(self):
        # 기본 상태
        self.current_step = 0  # 인사말부터 시작하므로 0으로 초기화
        self.total_questions = 4  # 공통 질문 3개 + 개별 질문 1개
        self.questions_completed = 0
        
        # 시간 관리
        self.current_phase = InterviewPhase.GREETING
        self.phase_start_time: Optional[datetime] = None
        self.answer_times: Dict[int, float] = {}  # 각 질문별 답변 시간 기록
        
        # 타이머 설정
        self.QUESTION_TIME_LIMIT = 30  # 질문 시간 제한 (초)
        self.ANSWER_TIME_LIMIT = 90   # 답변 시간 제한 (초)
        self.SUMMARY_TIME_LIMIT = 30   # 정리 시간 제한 (초)
        
        # 상태 플래그
        self.is_answering = False
        self.current_answer_complete = False
        self.timer_received = False
        self.first_response_sent = False

    def start_phase(self, phase: InterviewPhase) -> None:
        """새로운 단계를 시작합니다."""
        self.current_phase = phase
        self.phase_start_time = datetime.now()
        logger.info(f"[STATE] {phase.value} 단계 시작")

    def get_phase_elapsed_time(self) -> float:
        """현재 단계의 경과 시간을 반환합니다."""
        if not self.phase_start_time:
            return 0.0
        return (datetime.now() - self.phase_start_time).total_seconds()

    def is_phase_time_expired(self) -> bool:
        """현재 단계의 시간 제한이 초과되었는지 확인합니다."""
        elapsed = self.get_phase_elapsed_time()
        
        if self.current_phase == InterviewPhase.QUESTION:
            return elapsed >= self.QUESTION_TIME_LIMIT
        elif self.current_phase == InterviewPhase.ANSWER:
            return elapsed >= self.ANSWER_TIME_LIMIT
        elif self.current_phase == InterviewPhase.SUMMARY:
            return elapsed >= self.SUMMARY_TIME_LIMIT
        return False

    def start_question(self, step: int) -> None:
        """새로운 질문을 시작합니다."""
        if step <= self.total_questions and step >= self.current_step:  # >= 조건으로 변경하여 인사말에서 첫 질문 전환 허용
            self.current_step = step
            self.is_answering = False
            self.current_answer_complete = False
            self.first_response_sent = False
            self.timer_received = False
            self.start_phase(InterviewPhase.QUESTION)
            logger.info(f"[STATE] 질문 {step}/{self.total_questions} 시작")
        else:
            logger.error(f"[ERROR] 잘못된 질문 단계: {step}, 현재 단계: {self.current_step}")

    def start_answer(self) -> None:
        """답변 시작을 기록합니다."""
        if not self.is_answering and self.current_step <= self.total_questions:
            self.is_answering = True
            self.current_answer_complete = False
            self.start_phase(InterviewPhase.ANSWER)
            logger.info(f"[STATE] 질문 {self.current_step}/{self.total_questions}에 대한 답변 시작")

    def start_summary(self) -> None:
        """답변 정리 단계를 시작합니다."""
        if self.is_answering and self.get_phase_elapsed_time() >= self.ANSWER_TIME_LIMIT:
            self.start_phase(InterviewPhase.SUMMARY)
            logger.info(f"[STATE] 질문 {self.current_step}/{self.total_questions}에 대한 답변 정리 시작")

    def stop_answer(self) -> None:
        """답변을 종료하고 시간을 기록합니다."""
        if self.is_answering:
            elapsed = self.get_phase_elapsed_time()
            self.answer_times[self.current_step] = elapsed
            self.is_answering = False
            self.current_answer_complete = True
            self.questions_completed += 1
            logger.info(
                f"[STATE] 질문 {self.current_step}/{self.total_questions}에 대한 답변 종료 "
                f"(소요시간: {elapsed:.1f}초, 완료된 질문: {self.questions_completed}/{self.total_questions})"
            )

    def get_remaining_time(self) -> int:
        """현재 단계의 남은 시간을 반환합니다."""
        elapsed = self.get_phase_elapsed_time()
        
        if self.current_phase == InterviewPhase.QUESTION:
            return max(0, self.QUESTION_TIME_LIMIT - int(elapsed))
        elif self.current_phase == InterviewPhase.ANSWER:
            return max(0, self.ANSWER_TIME_LIMIT - int(elapsed))
        elif self.current_phase == InterviewPhase.SUMMARY:
            return max(0, self.SUMMARY_TIME_LIMIT - int(elapsed))
        return 0

    def can_proceed_to_next_question(self) -> bool:
        """다음 질문으로 넘어갈 수 있는지 확인합니다."""
        return (self.current_answer_complete and 
                self.questions_completed < self.total_questions and 
                self.current_step < self.total_questions and
                self.current_phase == InterviewPhase.SUMMARY and
                self.is_phase_time_expired())

    def is_interview_complete(self) -> bool:
        """면접이 완료되었는지 확인합니다."""
        return (self.questions_completed >= self.total_questions and 
                not self.is_answering and 
                self.current_answer_complete and
                self.current_phase == InterviewPhase.SUMMARY and
                self.is_phase_time_expired())

    def can_start_summary(self) -> bool:
        """답변 정리를 시작할 수 있는지 확인합니다."""
        return (self.current_phase == InterviewPhase.ANSWER and
                self.is_phase_time_expired() and
                not self.current_answer_complete)

    def get_time_context(self) -> str:
        """시간 관련 컨텍스트를 반환합니다."""
        if not self.phase_start_time:
            return "[시스템] 현재 진행중인 단계가 없습니다."

        remaining = self.get_remaining_time()
        phase_name = {
            InterviewPhase.QUESTION: "질문",
            InterviewPhase.ANSWER: "답변",
            InterviewPhase.SUMMARY: "정리",
            InterviewPhase.TRANSITION: "전환",
            InterviewPhase.GREETING: "인사"
        }[self.current_phase]
        
        if remaining > 0:
            return f"[시스템] {phase_name} 시간 {remaining}초 남음"
        else:
            return f"[시스템] {phase_name} 시간이 종료되었습니다."

    def get_question_status(self) -> dict:
        """현재 질문 상태를 반환합니다."""
        return {
            # 기본 상태
            "step": self.current_step,
            "total_questions": self.total_questions,
            "questions_completed": self.questions_completed,
            
            # 현재 단계 정보
            "current_phase": self.current_phase.value,
            "phase_elapsed_time": self.get_phase_elapsed_time(),
            "phase_remaining_time": self.get_remaining_time(),
            "phase_time_expired": self.is_phase_time_expired(),
            
            # 답변 상태
            "is_answering": self.is_answering,
            "current_answer_complete": self.current_answer_complete,
            "answer_times": self.answer_times,
            
            # 타이머 상태
            "timer_received": self.timer_received,
            "first_response_sent": self.first_response_sent
        }
