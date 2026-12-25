FROM python:3.12-slim

# Preinstall pytest at build time so runtime containers stay --network=none
RUN pip install --no-cache-dir pytest>=8.3.4

WORKDIR /workspace
