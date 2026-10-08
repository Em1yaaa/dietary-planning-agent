"""Family health, report parsing and kitchen-appliance integration.

The module deliberately keeps clinical observations separate from diagnoses.  It
supports dietary decision assistance only and never acts as a diagnostic system.
"""

from app.household_health.router import create_household_health_router

__all__ = ["create_household_health_router"]
