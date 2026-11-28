# migrations

Alembic migrations for this service's own schema live here.
`hello` owns no schema, so it has none. `auth`, `catalog` and `booking` add Alembic in Phase 1
(`make migrate`). Each service migrates only its own schema, using its own role.
