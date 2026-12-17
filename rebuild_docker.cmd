@echo off
REM Rebuild the local WordLLMs Docker image and prune dangling layers.
REM Run launch_docker.cmd afterward to start (or restart) the container with the new image.
docker build -t kauttoj/wordllms .
if errorlevel 1 exit /b %errorlevel%

docker image prune -f

echo Image rebuilt: kauttoj/wordllms
echo Run launch_docker.cmd to start the container.
