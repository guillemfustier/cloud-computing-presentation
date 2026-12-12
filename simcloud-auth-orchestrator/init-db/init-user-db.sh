#!/bin/bash
# Igual que el init-db.sh del profesor (lab 2): usuario hibernate/hibernate
# y BBDD develop + production.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<-EOSQL
    CREATE USER hibernate WITH PASSWORD 'hibernate' CREATEROLE;
    CREATE DATABASE develop OWNER hibernate;
    CREATE DATABASE production OWNER hibernate;
    GRANT ALL PRIVILEGES ON DATABASE develop, production TO hibernate;
EOSQL
