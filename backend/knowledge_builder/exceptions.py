"""Typed failures propagated by the knowledge tree builder."""


class KnowledgeBuilderError(Exception):
    """Base class for construction failures."""


class ArchetypeDispatchError(KnowledgeBuilderError):
    """The subject cannot be dispatched to a supported archetype."""


class EmbeddingError(KnowledgeBuilderError):
    """The online embedding service returned invalid data or failed."""


class InvariantViolationError(KnowledgeBuilderError):
    """A structural or mathematical invariant was violated."""


class PipelineRepairExhaustedError(InvariantViolationError):
    """The bounded model calls did not produce valid stage output."""


class AIResponseError(KnowledgeBuilderError):
    """The structured AI call failed or violated its response schema."""


class StaleBuildAttempt(KnowledgeBuilderError):
    """The build or block is owned by another attempt or has been stopped."""


class WorkerTimeWindowExceeded(KnowledgeBuilderError):
    """The worker reached its deadline for this build run."""

    def __init__(self, message, *, retry_delay=None):
        super().__init__(message)
        self.retry_delay = retry_delay
