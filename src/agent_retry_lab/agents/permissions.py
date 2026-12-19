"""Deterministic execution-time permissions enforced outside the language model."""

from dataclasses import dataclass, field

from agent_retry_lab.domain.errors import PermissionDeniedError


@dataclass(frozen=True, slots=True)
class PermissionPolicy:
    """Deterministic tool allowlist, operation caps, and approval requirements."""

    allowed_tools: frozenset[str] = field(
        default_factory=lambda: frozenset({"attach_file"})
    )
    approval_required_tools: frozenset[str] = field(default_factory=frozenset)
    max_operations_per_session: int = 10
    revoked_sessions: frozenset[str] = field(default_factory=frozenset)

    def check_allowed(
        self,
        *,
        session_id: str,
        tool_name: str,
        operations_so_far: int,
    ) -> None:
        """Raise ``PermissionDeniedError`` when live execution authority fails."""
        if session_id in self.revoked_sessions:
            raise PermissionDeniedError(
                f"Session '{session_id}' authority has been revoked"
            )
        if tool_name not in self.allowed_tools:
            raise PermissionDeniedError(
                f"Tool '{tool_name}' is not in the permitted allowlist"
            )
        if operations_so_far >= self.max_operations_per_session:
            raise PermissionDeniedError(
                f"Session '{session_id}' exceeded max operations "
                f"({self.max_operations_per_session})"
            )

    def requires_approval(self, tool_name: str) -> bool:
        return tool_name in self.approval_required_tools
