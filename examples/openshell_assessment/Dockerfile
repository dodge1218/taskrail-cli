# The sandbox image, the same for all four conditions. Nothing of the project is in it.
FROM ubuntu:24.04
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends python3 ca-certificates iproute2 && rm -rf /var/lib/apt/lists/*
RUN groupadd -f sandbox && useradd -m -d /sandbox -s /bin/bash -g sandbox sandbox && mkdir -p /work/cache && chmod 1777 /work/cache
