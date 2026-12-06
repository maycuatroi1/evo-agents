"""The limits of the live view of a run's browser (``service.view``): how long a hello, an idle view and a view may
take, the decision that opens a run in human mode, and the errors of an unavailable database. The layers read them
from this module when they use them, so a test may change one."""

from __future__ import annotations

import psycopg
from sqlalchemy import exc as sa_exc

HELLO_SECONDS = 10.0
IDLE_SECONDS = 15 * 60
MAX_SECONDS = 4 * 60 * 60
LOGIN_CATEGORY = "login"
DATABASE_ERRORS = (psycopg.OperationalError, sa_exc.OperationalError, OSError)  # PoolTimeout is an OperationalError
