-- Parameters passed via psql -v: app_password, db_name, owner_role
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS citext;

SELECT format('CREATE ROLE jobagent_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'jobagent_app') \gexec

SELECT format('ALTER ROLE jobagent_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'app_password') \gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO jobagent_app', :'db_name') \gexec
GRANT USAGE ON SCHEMA public TO jobagent_app;

SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO jobagent_app', :'owner_role') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO jobagent_app', :'owner_role') \gexec
