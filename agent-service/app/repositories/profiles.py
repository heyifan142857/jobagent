from __future__ import annotations

import json
from copy import deepcopy
from typing import Any
from uuid import uuid4

from ..store_sql import RowProxy, load_json
from .base import DEFAULT_USER_ID, ProfileConflict, _now


class ProfilesRepository:
    def read_user_profile(self, user_id: str | None = None) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        profile = self._default_user_profile(uid)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select profile_json from user_profile where user_id = ?", (uid,)
            ).fetchone()
        if row is not None:
            loaded = load_json(row["profile_json"])
            if isinstance(loaded, dict):
                profile = self._merge_profile(profile, loaded)
        profile["userId"] = uid
        return self._sanitize_profile(profile)

    def save_user_profile(self, profile: dict[str, Any], user_id: str | None = None) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        normalized = self._merge_profile(self._default_user_profile(uid), profile)
        normalized["userId"] = uid
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into user_profile(user_id, profile_json, updated_at)
                values (?, ?, current_timestamp)
                on conflict(user_id) do update set profile_json = excluded.profile_json, updated_at = current_timestamp
                """,
                (uid, json.dumps(normalized, ensure_ascii=False)),
            )
        return self.read_user_profile(uid)

    def propose_profile_update(
        self,
        *,
        operation: str,
        path: str,
        new_value: Any = None,
        old_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "eventId": f"profile_evt_{uuid4().hex}",
            "userId": user_id,
            "sessionId": session_id,
            "toolCallId": tool_call_id,
            "operation": operation,
            "path": path,
            "oldValue": old_value,
            "newValue": new_value,
            "reason": reason or "",
            "evidence": evidence or [],
            "confidence": confidence,
        }

    def create_pending_profile_update(
        self,
        *,
        source_type: str,
        operation: str,
        path: str,
        new_value: Any = None,
        old_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        proposal = self.propose_profile_update(
            operation=operation,
            path=path,
            new_value=new_value,
            old_value=old_value,
            reason=reason,
            evidence=evidence,
            confidence=confidence,
            user_id=user_id,
            session_id=session_id,
        )
        payload = {
            "userId": user_id,
            "sessionId": session_id,
            "sourceType": source_type,
            "operation": operation,
            "path": path,
            "oldValue": old_value,
            "newValue": new_value,
            "reason": reason or "",
            "evidence": evidence or [],
            "confidence": confidence,
            "status": "pending",
        }
        with self._tx(user_id) as connection:
            row = connection.execute(
                """
                insert into pending_profile_update(
                    user_id, session_id, source_type, operation, path,
                    old_value_json, new_value_json, reason, evidence_json, confidence, status, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', current_timestamp)
                returning id
                """,
                (
                    str(user_id),
                    session_id,
                    source_type,
                    operation,
                    path,
                    json.dumps(old_value, ensure_ascii=False),
                    json.dumps(new_value, ensure_ascii=False),
                    reason,
                    json.dumps(evidence or [], ensure_ascii=False),
                    confidence,
                ),
            ).fetchone()
            payload["id"] = int(row["id"])
            payload["eventId"] = proposal["eventId"]
        return payload

    @staticmethod
    def _pending_row_to_dict(row: RowProxy) -> dict[str, Any]:
        return {
            "id": row["id"],
            "userId": row["user_id"],
            "sessionId": row["session_id"],
            "sourceType": row["source_type"],
            "operation": row["operation"],
            "path": row["path"],
            "oldValue": load_json(row["old_value_json"]),
            "newValue": load_json(row["new_value_json"]),
            "reason": row["reason"] or "",
            "evidence": load_json(row["evidence_json"], []) or [],
            "confidence": row["confidence"],
            "status": row["status"],
            "decidedAt": row["decided_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def find_pending_update_by_evidence(
        self, evidence_0: str, *, user_id: str | None = None, path: str | None = None
    ) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        clauses = ["status = 'pending'", "evidence_json->>0 = ?", "user_id = ?"]
        params: list[Any] = [evidence_0, str(user_id)]
        if path:
            clauses.append("path = ?")
            params.append(path)
        with self._tx(user_id) as connection:
            row = connection.execute(
                f"select * from pending_profile_update where {' and '.join(clauses)} order by id desc limit 1",
                tuple(params),
            ).fetchone()
        return self._pending_row_to_dict(row) if row else None

    def list_pending_profile_updates(
        self, *, user_id: str | None = None, evidence: str | None = None, source_type: str | None = None
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        clauses = ["user_id = ?", "status = 'pending'"]
        params: list[Any] = [str(user_id)]
        if evidence:
            clauses.append("evidence_json->>0 = ?")
            params.append(evidence)
        if source_type:
            clauses.append("source_type = ?")
            params.append(source_type)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                f"select * from pending_profile_update where {' and '.join(clauses)} order by id desc",
                tuple(params),
            ).fetchall()
        return [self._pending_row_to_dict(row) for row in rows]

    def accept_pending_profile_update(
        self, update_id: int, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        with self.chat_transaction(None, None, user_id=user_id) as connection:
            row = connection.execute(
                "select * from pending_profile_update where id = ? and user_id = ? for update",
                (update_id, uid),
            ).fetchone()
            if row is None:
                return None
            if row["status"] != "pending":
                raise ProfileConflict("这条建议已处理，请刷新页面")
            current = self.read_user_profile(uid)
            old_value = load_json(row["old_value_json"])
            new_value = load_json(row["new_value_json"])
            actual = current
            for key in row["path"].split("."):
                actual = actual.get(key) if isinstance(actual, dict) else None
            if row["operation"] != "merge" and actual != old_value:
                raise ProfileConflict("该字段已修改，请刷新并核对当前画像，再决定是否忽略旧建议")
            self._commit_profile_update(
                operation=row["operation"],
                path=row["path"],
                new_value=new_value,
                old_value=actual,
                reason=row["reason"],
                evidence=load_json(row["evidence_json"], []) or [],
                confidence=row["confidence"],
                user_id=uid,
                session_id=row["session_id"],
            )
            connection.execute(
                """
                update pending_profile_update
                set status = 'accepted', decided_at = current_timestamp, updated_at = current_timestamp
                where id = ? and user_id = ?
                """,
                (update_id, uid),
            )
        return self.get_pending_profile_update(update_id, user_id=uid)

    def reject_pending_profile_update(
        self, update_id: int, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            changed = connection.execute(
                """
                update pending_profile_update
                set status = 'rejected', decided_at = current_timestamp, updated_at = current_timestamp
                where id = ? and user_id = ? and status = 'pending'
                """,
                (update_id, str(user_id)),
            )
            if not changed.rowcount:
                return None
        return self.get_pending_profile_update(update_id, user_id=user_id)

    def get_pending_profile_update(
        self, update_id: int, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select * from pending_profile_update where id = ? and user_id = ?",
                (update_id, str(user_id)),
            ).fetchone()
        return self._pending_row_to_dict(row) if row else None

    def list_user_profile_events(
        self, *, user_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        bounded_limit = max(1, min(200, int(limit or 50)))
        with self._tx(user_id) as connection:
            rows = connection.execute(
                "select * from user_profile_event where user_id = ? order by id desc limit ?",
                (str(user_id), bounded_limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "eventId": row["event_id"],
                "userId": row["user_id"],
                "sessionId": row["session_id"],
                "toolCallId": row["tool_call_id"],
                "operation": row["operation"],
                "path": row["path"],
                "oldValue": load_json(row["old_value_json"]),
                "newValue": load_json(row["new_value_json"]),
                "reason": row["reason"] or "",
                "evidence": load_json(row["evidence_json"], []) or [],
                "confidence": row["confidence"],
                "createdAt": row["created_at"],
            }
            for row in rows
        ]

    def edit_profile_fields(
        self, user_id: str, changes: list[dict[str, Any]], session_id: int | None
    ) -> dict[str, Any]:
        if not changes or len(changes) > len(self._ALLOWED_PROFILE_PATHS):
            raise ValueError("请提交有效的画像字段")
        with self.chat_transaction(None, None, user_id=user_id):
            profile = self.read_user_profile(user_id)
            seen = set()
            events = []
            for change in changes:
                if not isinstance(change, dict):
                    raise ValueError("画像字段格式有误")
                path = change.get("path")
                if (
                    not isinstance(path, str)
                    or path in seen
                    or "value" not in change
                    or path in {"updatedAt", "memorySummaryStructured"}
                ):
                    raise ValueError("画像字段缺失或重复")
                self._validate_profile_path(path)
                seen.add(path)
                original = profile
                for key in path.split("."):
                    original = original.get(key) if isinstance(original, dict) else None
                if "expectedValue" not in change or original != change["expectedValue"]:
                    raise ProfileConflict("画像已在其他地方修改，请刷新并核对后再保存")
                value = change["value"]
                if path == "interviewWeakPointItems":
                    if not isinstance(value, list) or not all(
                        isinstance(v, dict) and v.get("label") for v in value
                    ):
                        raise ValueError("面试薄弱点格式不正确")
                elif isinstance(original, list):
                    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                        raise ValueError("列表字段需要填写文本")
                elif not isinstance(original, str) or not isinstance(value, str):
                    raise ValueError("画像字段类型不匹配")
                result = self._commit_profile_update(
                    user_id=user_id,
                    operation="update",
                    path=path,
                    new_value=value,
                    session_id=session_id,
                    reason=str(change.get("reason") or "手动编辑画像"),
                    evidence=["memory_management_page"],
                    confidence=1.0,
                )
                profile = result["profile"]
                events.append(result["event"])
            return {"profile": profile, "events": events}

    def commit_profile_update(self, **kwargs: Any) -> dict[str, Any]:
        with self.chat_transaction(None, None, user_id=kwargs.get("user_id")):
            return self._commit_profile_update(**kwargs)

    def commit_profile_update_if_changed(
        self,
        *,
        operation: str,
        path: str,
        new_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        with self.chat_transaction(None, None, user_id=user_id):
            current = self.read_user_profile(user_id)
            old_value = current
            for key in path.split("."):
                old_value = old_value.get(key) if isinstance(old_value, dict) else None
            projected = self._apply_profile_operation(current, operation, path, new_value)
            next_value = projected
            for key in path.split("."):
                next_value = next_value.get(key) if isinstance(next_value, dict) else None
            if next_value == old_value:
                return {
                    "applied": False,
                    "reason": "no_change",
                    "path": path,
                    "oldValue": old_value,
                    "newValue": next_value,
                }
            result = self._commit_profile_update(
                operation=operation,
                path=path,
                new_value=new_value,
                old_value=old_value,
                reason=reason,
                evidence=evidence,
                confidence=confidence,
                user_id=user_id,
                session_id=session_id,
                tool_call_id=tool_call_id,
            )
            return {**result["event"], "applied": True, "autoApplied": True}

    def has_profile_event_by_evidence(
        self, evidence_0: str, *, user_id: str | None = None, path: str | None = None
    ) -> bool:
        user_id = self._request_uid(user_id)
        clauses = ["user_id = ?", "evidence_json->>0 = ?"]
        params: list[Any] = [str(user_id), evidence_0]
        if path:
            clauses.append("path = ?")
            params.append(path)
        with self._tx(user_id) as connection:
            row = connection.execute(
                f"select 1 from user_profile_event where {' and '.join(clauses)} limit 1",
                tuple(params),
            ).fetchone()
        return row is not None

    def accept_all_pending_profile_updates(self, *, user_id: str | None = None) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        pending = self.list_pending_profile_updates(user_id=user_id)
        accepted_count = 0
        conflict_ids: list[int] = []
        for item in pending:
            try:
                if self.accept_pending_profile_update(item["id"], user_id=user_id) is not None:
                    accepted_count += 1
            except ProfileConflict:
                conflict_ids.append(int(item["id"]))
        return {"acceptedCount": accepted_count, "conflictIds": conflict_ids}

    def _commit_profile_update(
        self,
        *,
        operation: str,
        path: str,
        new_value: Any = None,
        old_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        current = self.read_user_profile(user_id)
        old_value = current
        for key in path.split("."):
            old_value = old_value.get(key) if isinstance(old_value, dict) else None
        updated = self._apply_profile_operation(current, operation, path, new_value)
        updated["updatedAt"] = _now()
        updated.setdefault("sourceMap", {})[path] = (evidence or ["profile_update"])[0]
        if path == "interviewWeakPointItems":
            from ..profile_update_quality import active_weak_point_labels

            updated["interviewWeakPoints"] = active_weak_point_labels(
                updated.get("interviewWeakPointItems") or [],
            )
        if path == "memorySummary":
            updated["memorySummaryStructured"] = {
                "stableFacts": [],
                "rollingSummary": updated.get("memorySummary") or "",
                "recentFocus": [],
                "lastCompactedAt": None,
            }
        if path == "memorySummaryStructured":
            from ..profile_update_quality import render_memory_summary

            updated["memorySummary"] = render_memory_summary(
                updated.get("memorySummaryStructured") or {},
            )
        self.save_user_profile(updated, user_id)
        event = self.propose_profile_update(
            operation=operation,
            path=path,
            new_value=new_value,
            old_value=old_value,
            reason=reason,
            evidence=evidence,
            confidence=confidence,
            user_id=user_id,
            session_id=session_id,
            tool_call_id=tool_call_id,
        )
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into user_profile_event(
                    event_id, user_id, session_id, tool_call_id, operation, path,
                    old_value_json, new_value_json, reason, evidence_json, confidence
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["eventId"],
                    str(user_id),
                    session_id,
                    tool_call_id,
                    operation,
                    path,
                    json.dumps(old_value, ensure_ascii=False),
                    json.dumps(new_value, ensure_ascii=False),
                    reason,
                    json.dumps(evidence or [], ensure_ascii=False),
                    confidence,
                ),
            )
        return {
            "profile": self.read_user_profile(user_id),
            "event": event,
        }

    def _default_user_profile(self, user_id: str) -> dict[str, Any]:
        return {
            "userId": user_id,
            "basicInfo": {"name": "同学", "education": [], "experienceLevel": ""},
            "careerGoals": {
                "targetRoles": [],
                "targetCompanies": [],
                "preferredCities": [],
                "preferredIndustries": [],
            },
            "skills": [],
            "strengths": [],
            "weaknesses": [],
            "interviewWeakPoints": [],
            "interviewWeakPointItems": [],
            "resumeIssues": [],
            "memorySummary": "",
            "memorySummaryStructured": {
                "stableFacts": [],
                "rollingSummary": "",
                "recentFocus": [],
                "lastCompactedAt": None,
            },
            "sourceMap": {},
            "updatedAt": None,
        }

    def _sanitize_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        from ..profile_update_quality import (
            active_weak_point_labels,
            sanitize_memory_summary_structured,
            sanitize_weak_point_items,
        )

        sanitized = deepcopy(self._default_user_profile(profile.get("userId", DEFAULT_USER_ID)))
        sanitized = self._merge_profile(sanitized, profile)
        sanitized["basicInfo"]["name"] = self._sanitize_name(sanitized["basicInfo"].get("name"))
        sanitized["careerGoals"]["targetRoles"] = self._sanitize_target_roles(
            sanitized["careerGoals"].get("targetRoles") or []
        )
        sanitized["skills"] = self._merge_list([], sanitized.get("skills"))
        sanitized["strengths"] = self._merge_list([], sanitized.get("strengths"))
        sanitized["weaknesses"] = self._merge_list([], sanitized.get("weaknesses"))
        sanitized["interviewWeakPoints"] = self._merge_list([], sanitized.get("interviewWeakPoints"))
        sanitized["resumeIssues"] = self._merge_list([], sanitized.get("resumeIssues"))
        sanitized["interviewWeakPointItems"] = sanitize_weak_point_items(
            sanitized.get("interviewWeakPointItems"),
            fallback_labels=sanitized.get("interviewWeakPoints") or [],
        )
        existing_labels = active_weak_point_labels(
            sanitized.get("interviewWeakPointItems") or [],
        )
        if existing_labels != sanitized["interviewWeakPoints"] and sanitized.get("interviewWeakPointItems"):
            sanitized["interviewWeakPointItems"] = sanitize_weak_point_items(
                [],
                fallback_labels=sanitized["interviewWeakPoints"] or [],
            )
            existing_labels = active_weak_point_labels(
                sanitized.get("interviewWeakPointItems") or [],
            )
        sanitized["interviewWeakPoints"] = existing_labels
        sanitized["memorySummaryStructured"] = sanitize_memory_summary_structured(
            sanitized.get("memorySummaryStructured"),
        )
        structured = sanitized.get("memorySummaryStructured") or {}
        explicit_summary = profile.get("memorySummary") if isinstance(profile, dict) else None
        if (
            structured.get("rollingSummary") or structured.get("stableFacts") or structured.get("recentFocus")
        ) and not explicit_summary:
            from ..profile_update_quality import render_memory_summary

            sanitized["memorySummary"] = render_memory_summary(structured)
        return sanitized

    def is_meaningful_profile(self, profile: dict[str, Any] | None) -> bool:
        if not isinstance(profile, dict):
            return False
        basics = profile.get("basicInfo") or {}
        if str(basics.get("name") or "").strip() not in {"", "同学"}:
            return True
        if any(
            (profile.get(key) or [])
            for key in ("skills", "strengths", "weaknesses", "interviewWeakPoints", "resumeIssues")
        ):
            return True
        goals = profile.get("careerGoals") or {}
        if any(self._sanitize_target_roles(goals.get(key) or []) for key in ("targetRoles",)):
            return True
        if any(goals.get(key) for key in ("preferredCities", "preferredIndustries")):
            return True
        if str(profile.get("memorySummary") or "").strip():
            return True
        return False

    def _merge_profile(self, base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
        merged = deepcopy(base)
        for key, value in incoming.items():
            if key == "skills":
                from ..domain_tools.resume import clean_skill_list

                merged[key] = clean_skill_list(self._merge_list(merged.get(key), value))
            elif key in {"strengths", "weaknesses", "interviewWeakPoints", "resumeIssues"}:
                merged[key] = self._merge_list(merged.get(key), value)
            elif key == "careerGoals" and isinstance(value, dict):
                merged[key].update(
                    {
                        k: self._merge_list(merged[key].get(k), v)
                        for k, v in value.items()
                        if isinstance(v, list)
                    }
                )
            elif key == "basicInfo" and isinstance(value, dict):
                merged[key].update({k: v for k, v in value.items() if v is not None})
            elif key == "sourceMap" and isinstance(value, dict):
                merged[key].update(value)
            elif key not in {"updatedAt"}:
                merged[key] = value
        merged["updatedAt"] = incoming.get("updatedAt") or _now()
        return merged

    _ALLOWED_PROFILE_PATHS: frozenset[str] = frozenset(
        {
            "basicInfo.name",
            "basicInfo.education",
            "basicInfo.email",
            "basicInfo.phone",
            "careerGoals.targetRoles",
            "careerGoals.targetCompanies",
            "careerGoals.preferredCities",
            "careerGoals.preferredIndustries",
            "skills",
            "strengths",
            "weaknesses",
            "interviewWeakPoints",
            "interviewWeakPointItems",
            "resumeIssues",
            "memorySummary",
            "memorySummaryStructured",
            "updatedAt",
        }
    )

    def _validate_profile_path(self, path: str) -> None:
        if not path:
            raise ValueError("path must not be empty")
        if path not in self._ALLOWED_PROFILE_PATHS:
            raise ValueError(
                f"profile path {path!r} is not allowed; "
                f"valid paths: {', '.join(sorted(self._ALLOWED_PROFILE_PATHS))}"
            )

    def _apply_profile_operation(
        self, profile: dict[str, Any], operation: str, path: str, new_value: Any
    ) -> dict[str, Any]:
        self._validate_profile_path(path)
        updated = deepcopy(profile)
        segments = [segment for segment in path.split(".") if segment]
        if not segments:
            return updated
        target = updated
        for segment in segments[:-1]:
            if isinstance(target, dict):
                target = target.setdefault(segment, {})
            else:
                return updated
        leaf = segments[-1]
        if operation == "remove":
            if isinstance(target, dict):
                target.pop(leaf, None)
        elif operation == "merge":
            if isinstance(target, dict):
                existing_value = target.get(leaf)
                if isinstance(existing_value, list) or isinstance(new_value, list):
                    target[leaf] = self._merge_list(existing_value or [], new_value or [])
                elif isinstance(existing_value, dict) and isinstance(new_value, dict):
                    target[leaf] = {**existing_value, **new_value}
                else:
                    target[leaf] = new_value
        elif operation in {"add", "update", "confirm"}:
            if isinstance(target, dict):
                target[leaf] = new_value
        return updated

    def profile_to_candidate(
        self,
        profile: dict[str, Any] | None,
        *,
        latest_asset: dict[str, Any] | None = None,
        portrait: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not profile:
            return None
        basic = profile.get("basicInfo") or {}
        goals = profile.get("careerGoals") or {}
        skills = self._merge_list([], profile.get("skills") or [])
        if portrait:
            skills = self._merge_list(skills, portrait.get("skills") or [])
        if latest_asset and latest_asset.get("structuredContent"):
            structured = latest_asset["structuredContent"]
            if isinstance(structured, dict) and structured.get("skills"):
                from ..domain_tools.resume import clean_skill_list

                asset_skills = clean_skill_list(structured.get("skills") or [])
                if asset_skills:
                    skills = asset_skills
        if skills:
            from ..domain_tools.resume import clean_skill_list as _csl

            skills = _csl(skills)
        target_roles = self._sanitize_target_roles(self._merge_list([], goals.get("targetRoles") or []))
        if portrait:
            target_roles = self._sanitize_target_roles(
                self._merge_list(
                    target_roles, portrait.get("targetRoles") or portrait.get("target_roles") or []
                )
            )
        summary = str(profile.get("memorySummary") or "").strip()
        if not summary and latest_asset and latest_asset.get("renderedMarkdown"):
            summary = str(latest_asset.get("renderedMarkdown") or "")[:400]
        if not summary and portrait:
            summary = str(portrait.get("summary") or "")
        preferred_cities = self._merge_list([], goals.get("preferredCities") or [])
        candidate = {
            "name": str(basic.get("name") or "同学").strip() or "同学",
            "targetRole": target_roles[0] if target_roles else "",
            "summary": summary,
            "skills": skills,
            "projects": [],
            "preferredCity": preferred_cities[0] if preferred_cities else None,
            "experienceLevel": basic.get("experienceLevel") or None,
        }
        if latest_asset and latest_asset.get("structuredContent"):
            structured = latest_asset["structuredContent"]
            if isinstance(structured, dict):
                candidate["projects"] = self._merge_list([], structured.get("projects") or [])
        return candidate

    def _sanitize_name(self, value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return "同学"
        if any(
            marker in text
            for marker in (
                "性别:",
                "出生年月",
                "教育背景",
                "个人主⻚",
                "个人主页",
                "简历",
                "项目",
                "实习",
                "工作经历",
            )
        ):
            return "同学"
        return text[:20]

    def _sanitize_target_roles(self, values: list[str] | None) -> list[str]:
        from ..target_role_normalize import REJECT_MARKERS

        result: list[str] = []
        for item in values or []:
            text = str(item).strip()
            if not text:
                continue
            if len(text) > 50:
                continue
            if any(marker in text for marker in REJECT_MARKERS):
                continue
            if text not in result:
                result.append(text)
        return result[:5]

    def _merge_list(self, existing: Any, incoming: list[str] | None) -> list[str]:
        result = []
        for item in [*(existing or []), *(incoming or [])]:
            text = str(item).strip()
            if text and text not in result:
                result.append(text)
        return result[:20]
