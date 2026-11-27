-- Part 2: read-only database role used by the Langflow SQL tool.
--
-- The agents generate SQL from natural language, so they connect with the least
-- privilege needed: SELECT on support_requests only. A wrong query or a prompt
-- injection cannot modify data or read other tables (such as document_chunks).
--
-- The password is a local-development default, like the others in docker-compose.yml.
-- Change it for any shared environment.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'support_agent') THEN
        CREATE ROLE support_agent LOGIN PASSWORD 'support_agent_password';
    END IF;
END
$$;

-- Defense in depth: every transaction is read-only, even if a write grant is added by mistake.
ALTER ROLE support_agent SET default_transaction_read_only = on;
-- Stop runaway queries (e.g. an accidental cross join) after 5 seconds.
ALTER ROLE support_agent SET statement_timeout = '5s';

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM support_agent;
GRANT USAGE ON SCHEMA public TO support_agent;
GRANT SELECT ON support_requests TO support_agent;
