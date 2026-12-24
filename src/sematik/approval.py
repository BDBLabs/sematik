# AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
# AI-Provider: opencode
# AI-Tool: OpenCode
# AI-Role: Author

"""Store-independent immutable approval token (ADR-0008 §3)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class VerifiedApproval:
    approval_id: str
    mapping_digest: str
    plan_digest: str
    approver: str
    policy_id: str
    approval_digest: str
