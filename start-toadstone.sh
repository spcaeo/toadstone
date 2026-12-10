#!/bin/bash

# Start Toadstone - tries Docker first, falls back to Python

mkdir -p data

# macOS runs AirPlay Receiver on port 5000, so a Mac gets 5001 unless told
# otherwise. PORT covers both paths; EXTERNAL_PORT is what docker-compose.yml
# reads.
if [[ "$OSTYPE" == "darwin"* ]]; then
    DEFAULT_PORT=5001
else
    DEFAULT_PORT=5000
fi
PORT="${PORT:-${EXTERNAL_PORT:-$DEFAULT_PORT}}"
export EXTERNAL_PORT="$PORT"
URL="http://localhost:$PORT"

echo "Checking for Docker..."
if docker compose version &> /dev/null; then
    if ! docker info &> /dev/null; then
        echo "Docker is installed but not running."
        echo "Start Docker (Docker Desktop on Mac), wait until it is running, then run this again."
        exit 1
    fi

    echo "Docker found! Starting Toadstone with Docker..."
    docker compose up -d

    # Wait for the service to be ready
    echo "Waiting for Toadstone to start..."
    sleep 3

    # Check if container is running
    if docker ps --format "{{.Names}}" | grep -qx toadstone; then
        echo ""
        echo "================================================================================"
        echo "Toadstone is running!"
        echo "Opening browser to $URL"
        echo ""
        echo "Press Ctrl+C to stop Toadstone and exit"
        echo "DO NOT close this terminal or Toadstone will keep running in the background!"
        echo "================================================================================"
        echo ""

        # Detect OS and open browser
        if [[ "$OSTYPE" == "linux-gnu"* ]]; then
            xdg-open "$URL" 2>/dev/null || sensible-browser "$URL"
        elif [[ "$OSTYPE" == "darwin"* ]]; then
            open "$URL"
        else
            echo "Please open $URL in your browser"
        fi

        # Trap Ctrl+C to gracefully shutdown
        trap 'echo ""; echo "Stopping Toadstone..."; docker compose down; exit 0' INT

        # Keep terminal open and show logs
        echo "Showing live logs (press Ctrl+C to stop):"
        echo ""
        docker compose logs -f
    else
        echo "Error: Toadstone container failed to start"
        docker compose logs
        exit 1
    fi
else
    echo "Docker not found. Checking for Python..."

    # Python 3.11+, same as the Docker image
    if ! command -v python3 &> /dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        echo "Python 3.11 or later not found!"
        echo ""
        echo "Installation instructions:"
        echo "  Ubuntu/Debian: sudo apt install python3 python3-venv"
        echo "  macOS: brew install python"
        echo "  Or download from: https://www.python.org/downloads/"
        exit 1
    fi

    # Own environment: Homebrew and recent Linux Python refuse global pip installs (PEP 668)
    if [ ! -x .venv/bin/python ]; then
        echo "Creating a Python environment in .venv..."
        if ! python3 -m venv .venv; then
            echo "Could not create the Python environment!"
            echo "  Ubuntu/Debian: sudo apt install python3-venv"
            exit 1
        fi
    fi

    echo "Installing Python packages from requirements.txt..."
    if ! .venv/bin/python -m pip install --quiet -r requirements.txt; then
        echo "Failed to install dependencies!"
        exit 1
    fi

    echo "Installing Playwright browser..."
    if ! .venv/bin/python -m playwright install chromium; then
        echo "Failed to install the Playwright browser!"
        exit 1
    fi

    # main.py opens the browser itself once the server is up
    echo "Starting Toadstone in local mode on $URL..."
    .venv/bin/python main.py -l --port "$PORT"
fi
