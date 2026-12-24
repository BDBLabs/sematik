# AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
# AI-Provider: opencode
# AI-Tool: OpenCode
# AI-Role: Author

"""Store-independent immutable approval token (ADR-0008 §3)."""

from dataclasses import dataclass


_ISSUED_TOKENS: dict[int, object] = {}


def is_issued_token(token: object) -> bool:
    registered = _ISSUED_TOKENS.get(id(token))
    return registered is token


@dataclass(frozen=True, init=False)
class VerifiedApproval:
    approval_id: str
    mapping_digest: str
    plan_digest: str
    approver: str
    policy_id: str
    approval_digest: str
    _nonce: str = ""

    def __post_init__(self) -> None:
        raise TypeError("VerifiedApproval can only be issued by sematik.control.verify_approval")

    def __init__(self, *, approval_id: str, mapping_digest: str,
                 plan_digest: str, approver: str, policy_id: str,
                 approval_digest: str) -> None:
        raise TypeError("VerifiedApproval can only be issued by sematik.control.verify_approval")
