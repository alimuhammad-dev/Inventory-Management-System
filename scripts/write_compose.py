import pathlib

content = """name: inventoryos

services:
  db:
    image: postgres:18
    container_name: inventoryos-db
    environment:
      POSTGRES_DB: inventoryos
      POSTGRES_USER: inventoryos_admin
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    ports:
      - "127.0.0.1:${POSTGRES_PORT:-5434}:5432"
    volumes:
      - inventoryos_pgdata:/var/lib/postgresql
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U inventoryos_admin -d inventoryos"]
      interval: 5s
      timeout: 3s
      retries: 12

  backend:
    image: inventoryos-backend
    profiles: ["tools"]
    working_dir: /project/backend
    environment:
      PYTHONPATH: /project/backend/src
      DB_HOST: db
      DB_PORT: "5432"
      DB_NAME: inventoryos
      DB_ADMIN_USER: ${DB_ADMIN_USER}
      DB_ADMIN_PASSWORD: ${DB_ADMIN_PASSWORD}
      APP_DB_USER: ${APP_DB_USER}
      APP_DB_PASSWORD: ${APP_DB_PASSWORD}
      MIGRATION_DB_USER: ${MIGRATION_DB_USER}
      MIGRATION_DB_PASSWORD: ${MIGRATION_DB_PASSWORD}
      SECRET_KEY: ${SECRET_KEY}
      ENV: development
      CORS_ORIGINS: ${CORS_ORIGINS}
    volumes:
      - ./:/project
    depends_on:
      db:
        condition: service_healthy

  api:
    image: inventoryos-backend
    profiles: ["dev"]
    working_dir: /project/backend
    command: ["python", "-m", "uvicorn", "inventory_os.main:app", "--host", "0.0.0.0", "--port", "8000"]
    environment:
      PYTHONPATH: /project/backend/src
      DB_HOST: db
      DB_PORT: "5432"
      DB_NAME: inventoryos
      DB_ADMIN_USER: ${DB_ADMIN_USER}
      DB_ADMIN_PASSWORD: ${DB_ADMIN_PASSWORD}
      APP_DB_USER: ${APP_DB_USER}
      APP_DB_PASSWORD: ${APP_DB_PASSWORD}
      MIGRATION_DB_USER: ${MIGRATION_DB_USER}
      MIGRATION_DB_PASSWORD: ${MIGRATION_DB_PASSWORD}
      SECRET_KEY: ${SECRET_KEY}
      ENV: development
      CORS_ORIGINS: ${CORS_ORIGINS}
    ports:
      - "127.0.0.1:8000:8000"
    volumes:
      - ./:/project
    depends_on:
      db:
        condition: service_healthy

  web:
    image: node:24-bookworm-slim
    profiles: ["dev"]
    working_dir: /project/frontend
    command: ["sh", "scripts/web-run.sh"]
    environment:
      VITE_DEV_API_TARGET: http://api:8000
    ports:
      - "127.0.0.1:5173:5173"
    volumes:
      - ./:/project
      - frontend_web_node_modules:/project/frontend/node_modules
    depends_on:
      db:
        condition: service_healthy
      api:
        condition: service_started

  e2e:
    image: mcr.microsoft.com/playwright:v1.65.2-noble
    profiles: ["dev"]
    user: root
    working_dir: /project/frontend
    command: ["sh", "scripts/e2e-run.sh"]
    environment:
      VITE_DEV_API_TARGET: http://api:8000
    volumes:
      - ./:/project
      - frontend_node_modules:/project/frontend/node_modules
    depends_on:
      db:
        condition: service_healthy
      api:
        condition: service_started

volumes:
  inventoryos_pgdata:
  frontend_node_modules:
  frontend_web_node_modules:
"""
pathlib.Path("compose.yaml").write_text(content)
print("compose-written")