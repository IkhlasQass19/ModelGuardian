-- The official PostgreSQL image runs this file on first initialization.
\getenv app_password GUARDIAN_DB_PASSWORD
\getenv tracking_password MLFLOW_DB_PASSWORD
\getenv scheduling_password AIRFLOW_DB_PASSWORD
CREATE ROLE guardian LOGIN PASSWORD :'app_password';
CREATE ROLE tracking LOGIN PASSWORD :'tracking_password';
CREATE ROLE scheduling LOGIN PASSWORD :'scheduling_password';
CREATE DATABASE guardian OWNER guardian;
CREATE DATABASE mlflow OWNER tracking;
CREATE DATABASE airflow OWNER scheduling;
REVOKE CONNECT ON DATABASE guardian, mlflow, airflow FROM PUBLIC;
GRANT CONNECT ON DATABASE guardian TO guardian;
GRANT CONNECT ON DATABASE mlflow TO tracking;
GRANT CONNECT ON DATABASE airflow TO scheduling;
