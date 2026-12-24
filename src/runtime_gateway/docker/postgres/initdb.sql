-- Each Compose project is mode-scoped; create both names only to make fresh provisioning idempotent.
SELECT format('CREATE DATABASE %I', name)
FROM (VALUES ('log_runtime_factory'), ('log_runtime_mp')) AS modes(name)
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = modes.name)
\gexec
