"""反馈服务 - 支持 Bad Case 管理和迭代改进"""
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.logger import app_logger
from app.core.exceptions import AppException
from app.models.feedback import (
    Feedback, BadCase, ImprovementRecord,
    FeedbackType, BadCaseCategory, ResolutionStatus
)


class FeedbackService:
    """反馈服务"""
    
    def __init__(self, db: AsyncSession):
        self.db = db
    
    async def add_feedback(
        self,
        feedback_type: FeedbackType,
        input_text: str,
        output_text: str,
        rating: Optional[int] = None,
        comment: Optional[str] = None,
        metrics: Optional[Dict[str, float]] = None,
        corrections: Optional[List[str]] = None,
        context: Optional[Dict[str, Any]] = None
    ) -> Feedback:
        """添加反馈"""
        feedback = Feedback(
            feedback_id=f"fb_{uuid.uuid4().hex}",
            type=feedback_type,
            input_text=input_text,
            output_text=output_text,
            rating=rating,
            comment=comment,
            metrics=metrics,
            corrections=corrections,
            context=context
        )
        
        self.db.add(feedback)
        await self.db.commit()
        await self.db.refresh(feedback)
        
        # 自动创建 Bad Case（评分低于3分或失败类型）
        if (rating is not None and rating < 3) or feedback_type == FeedbackType.FAILURE:
            await self._auto_create_bad_case(feedback)
        
        app_logger.info(f"[Feedback] 添加反馈: {feedback.feedback_id}")
        return feedback
    
    async def _auto_create_bad_case(self, feedback: Feedback) -> Optional[BadCase]:
        """自动创建 Bad Case"""
        return await self.promote_feedback(
            feedback.feedback_id, self._determine_category(feedback),
            priority="high" if (feedback.rating is not None and feedback.rating <= 2) else "medium",
        )

    async def promote_feedback(
        self, feedback_id: str, category: BadCaseCategory,
        *, priority: str, expected_output: str | None = None,
    ) -> BadCase:
        result = await self.db.execute(
            select(Feedback).where(Feedback.feedback_id == feedback_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        feedback = result.scalar_one_or_none()
        if feedback is None:
            raise AppException("反馈不存在", 404)
        if feedback.bad_case_id is not None:
            existing = await self.db.get(BadCase, feedback.bad_case_id)
            if existing is not None:
                return existing
        bad_case = BadCase(
            bad_case_id=f"bc_{uuid.uuid4().hex}",
            category=category,
            input_text=feedback.input_text or "",
            actual_output=feedback.output_text or "",
            priority=priority,
            expected_output=expected_output,
        )
        self.db.add(bad_case)
        await self.db.flush()
        feedback.bad_case_id = bad_case.id
        await self.db.commit()
        return bad_case
    
    def _determine_category(self, feedback: Feedback) -> BadCaseCategory:
        """确定 Bad Case 分类"""
        output = feedback.output_text.lower()
        
        if feedback.type == FeedbackType.CORRECTION or feedback.corrections:
            return BadCaseCategory.FACTUAL_ERROR
        
        if any(phrase in output for phrase in ["不知道", "无法回答", "缺少信息"]):
            return BadCaseCategory.INCOMPLETE
        
        if any(phrase in output for phrase in ["错误", "不正确", "不对"]):
            return BadCaseCategory.FACTUAL_ERROR
        
        return BadCaseCategory.OTHER
    
    async def add_bad_case(
        self,
        input_text: str,
        actual_output: str,
        category: BadCaseCategory,
        expected_output: Optional[str] = None,
        priority: str = "medium"
    ) -> BadCase:
        """手动添加 Bad Case"""
        bad_case = BadCase(
            bad_case_id=f"bc_{uuid.uuid4().hex}",
            category=category,
            input_text=input_text,
            actual_output=actual_output,
            expected_output=expected_output,
            priority=priority
        )
        
        self.db.add(bad_case)
        await self.db.commit()
        await self.db.refresh(bad_case)
        
        app_logger.info(f"[Feedback] 添加 Bad Case: {bad_case.bad_case_id}")
        return bad_case
    
    async def get_bad_case(self, bad_case_id: str) -> Optional[BadCase]:
        """获取 Bad Case"""
        result = await self.db.execute(
            select(BadCase).where(BadCase.bad_case_id == bad_case_id)
        )
        return result.scalars().first()
    
    async def get_case_source_feedback(self, case_id: int) -> Feedback | None:
        return await self.db.scalar(
            select(Feedback).where(Feedback.bad_case_id == case_id).order_by(Feedback.id).limit(1)
        )

    async def get_bad_cases(
        self,
        category: Optional[BadCaseCategory] = None,
        status: Optional[ResolutionStatus] = None,
        priority: Optional[str] = None,
        limit: int = 20,
        offset: int = 0
    ) -> List[BadCase]:
        """获取 Bad Case 列表"""
        query = select(BadCase)
        
        if category:
            query = query.where(BadCase.category == category)
        if status:
            query = query.where(BadCase.resolution_status == status)
        if priority:
            query = query.where(BadCase.priority == priority)
        
        query = query.order_by(BadCase.timestamp.desc()).limit(limit).offset(offset)
        
        result = await self.db.execute(query)
        return result.scalars().all()

    async def get_improvements(self, bad_case_id: int) -> List[ImprovementRecord]:
        result = await self.db.execute(
            select(ImprovementRecord)
            .where(ImprovementRecord.bad_case_id == bad_case_id)
            .order_by(ImprovementRecord.implemented_at.desc(), ImprovementRecord.id.desc())
        )
        return list(result.scalars().all())
    
    async def update_bad_case(
        self,
        bad_case_id: str,
        **kwargs
    ) -> Optional[BadCase]:
        """更新 Bad Case"""
        bad_case = await self.get_bad_case(bad_case_id)
        if not bad_case:
            return None
        
        for key, value in kwargs.items():
            if hasattr(bad_case, key):
                setattr(bad_case, key, value)
        
        bad_case.updated_at = datetime.now()
        await self.db.commit()
        await self.db.refresh(bad_case)
        
        app_logger.info(f"[Feedback] 更新 Bad Case: {bad_case_id}")
        return bad_case
    
    async def analyze_bad_case(self, bad_case_id: str) -> BadCase:
        """分析 Bad Case 并生成改进建议"""
        bad_case = await self.get_bad_case(bad_case_id)
        if not bad_case:
            raise ValueError(f"Bad Case 不存在: {bad_case_id}")
        
        analysis = self._generate_analysis(bad_case)
        improvement_plan = self._generate_improvement_plan(bad_case)
        
        bad_case.analysis = analysis
        bad_case.improvement_plan = improvement_plan
        bad_case.resolution_status = ResolutionStatus.ANALYZED
        
        await self.db.commit()
        await self.db.refresh(bad_case)
        
        app_logger.info(f"[Feedback] 分析 Bad Case: {bad_case_id}")
        return bad_case
    
    def _generate_analysis(self, bad_case: BadCase) -> str:
        """生成可核验的确定性分析，不伪造模型评分。"""
        analysis_parts = []
        
        if bad_case.category == BadCaseCategory.FACTUAL_ERROR:
            analysis_parts.append("问题类型：事实错误")
        elif bad_case.category == BadCaseCategory.INCOMPLETE:
            analysis_parts.append("问题类型：回答不完整")
        else:
            analysis_parts.append(f"问题类型：{bad_case.category.value}")
        
        analysis_parts.append(
            "是否提供期望输出：" + ("是" if bad_case.expected_output else "否")
        )
        analysis_parts.append("建议：补充人工期望输出，加入统一离线回归集后再验证修复效果。")
        
        return "\n".join(analysis_parts)
    
    def _generate_improvement_plan(self, bad_case: BadCase) -> str:
        """生成改进计划"""
        plan_items = []
        
        if bad_case.category == BadCaseCategory.FACTUAL_ERROR:
            plan_items.append("1. 验证回答中的事实准确性")
            plan_items.append("2. 补充正确信息到知识库")
            plan_items.append("3. 优化检索策略确保获取准确信息")
        
        elif bad_case.category == BadCaseCategory.INCOMPLETE:
            plan_items.append("1. 分析回答缺失的信息")
            plan_items.append("2. 优化Prompt模板增加完整性检查")
            plan_items.append("3. 增加多轮追问能力")
        
        else:
            plan_items.append("1. 分析问题根本原因")
            plan_items.append("2. 根据具体问题制定改进措施")
            plan_items.append("3. 验证改进效果")
        
        plan_items.append("\n优先级：" + ("高" if bad_case.priority == "high" else "中"))
        
        return "\n".join(plan_items)
    
    async def add_improvement_record(
        self,
        bad_case_id: str,
        action_type: str,
        description: str,
        details: Optional[Dict[str, Any]] = None
    ) -> ImprovementRecord:
        """添加改进记录"""
        bad_case = await self.get_bad_case(bad_case_id)
        if not bad_case:
            raise ValueError(f"Bad Case 不存在: {bad_case_id}")
        
        record = ImprovementRecord(
            improvement_id=f"imp_{uuid.uuid4().hex}",
            bad_case_id=bad_case.id,
            action_type=action_type,
            description=description,
            details=details
        )
        
        self.db.add(record)
        await self.db.commit()
        await self.db.refresh(record)
        
        # 更新 Bad Case 状态
        bad_case.resolution_status = ResolutionStatus.IMPROVED
        await self.db.commit()
        
        app_logger.info(f"[Feedback] 添加改进记录: {record.improvement_id}")
        return record
    
    async def verify_improvement(self, improvement_id: str, verification_result: str) -> ImprovementRecord:
        """验证改进效果"""
        query_result = await self.db.execute(
            select(ImprovementRecord).where(ImprovementRecord.improvement_id == improvement_id)
        )
        record = query_result.scalars().first()
        
        if not record:
            raise ValueError(f"改进记录不存在: {improvement_id}")
        
        record.verification_result = verification_result
        record.verified_at = datetime.now()
        
        await self.db.commit()
        await self.db.refresh(record)
        
        # 如果验证通过，更新 Bad Case 状态
        if verification_result == "passed":
            bad_case = await self.get_bad_case_by_id(record.bad_case_id)
            if bad_case:
                bad_case.resolution_status = ResolutionStatus.VERIFIED
                await self.db.commit()
        
        app_logger.info(f"[Feedback] 验证改进记录: {improvement_id} -> {verification_result}")
        return record
    
    async def get_bad_case_by_id(self, id: int) -> Optional[BadCase]:
        """通过ID获取 Bad Case"""
        result = await self.db.execute(
            select(BadCase).where(BadCase.id == id)
        )
        return result.scalars().first()
    
    async def get_feedbacks(
        self,
        feedback_type: Optional[FeedbackType] = None,
        limit: int = 20,
        offset: int = 0
    ) -> List[Feedback]:
        """获取反馈列表"""
        query = select(Feedback)
        
        if feedback_type:
            query = query.where(Feedback.type == feedback_type)
        
        query = query.order_by(Feedback.timestamp.desc()).limit(limit).offset(offset)
        
        result = await self.db.execute(query)
        return result.scalars().all()
    
    async def analyze_bad_case_patterns(self, limit: int = 10) -> List[Dict[str, Any]]:
        """分析 Bad Case 模式"""
        # 获取按分类统计
        result = await self.db.execute(
            select(BadCase.category, func.count(BadCase.id))
            .group_by(BadCase.category)
            .order_by(func.count(BadCase.id).desc())
        )
        
        patterns = []
        for category, count in result.all()[:limit]:
            patterns.append({
                "category": category.value,
                "count": count,
                "percentage": round(count / (await self._get_total_bad_cases()) * 100, 2)
            })
        
        return patterns
    
    async def _get_total_bad_cases(self) -> int:
        """获取 Bad Case 总数"""
        result = await self.db.execute(select(func.count(BadCase.id)))
        return result.scalar() or 0


async def get_feedback_service(db: AsyncSession) -> FeedbackService:
    """获取反馈服务实例"""
    return FeedbackService(db)
