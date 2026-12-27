import asyncio
import json

from aml_agent_runtime import (
    InvestigationPlan,
    PlanStep,
    ScriptedChatModel,
    StructuredPlanGenerator,
)

PLAN = InvestigationPlan(
    steps=[
        PlanStep(
            specialist="transaction_analyst",
            objective="Review transaction evidence for the assigned case.",
        ),
        PlanStep(
            specialist="customer_profile_analyst",
            objective="Review customer profile evidence for the assigned case.",
        ),
        PlanStep(
            specialist="network_analyst",
            objective="Review counterparty network evidence for the assigned case.",
        ),
        PlanStep(
            specialist="narrative_writer",
            objective="Write a cited narrative from the specialist findings.",
        ),
    ]
)


async def main() -> None:
    model = ScriptedChatModel([json.dumps(PLAN.model_dump())])
    generator = StructuredPlanGenerator(
        model,
        [step.specialist for step in PLAN.steps],
    )
    plan = await generator.generate(
        "Review the supplied synthetic case evidence.", run_id="rehearsal"
    )
    print(json.dumps(plan.model_dump(), sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
