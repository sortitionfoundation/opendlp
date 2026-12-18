# This file is in the git repo root, so outside of the directory claude runs.
# So claude should not try to run the jobs in this file.

# It is assumed the server names below are set up in your ~/.ssh/config file
# - opendlp-prod
# - opendlp-test
#
# For example:
#
# Host opendlp-test
#     Hostname opendlpstaging.vs.mythic-beasts.com

# `docker pussh` also needs to be set up - and the double-s in pussh is NOT a typo
# See https://github.com/psviderski/unregistry#installation for how to do that

default: safe-option

# the default option should not do a deploy
safe-option:
  @echo "not deploying by default"

# deploy the latest github docker image build to the test/demo server
deploy-opendlp-test:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  ssh opendlp-test sudo -u opendlp just --justfile /var/lib/opendlp/justfile update

# deploy the latest github docker image build to production
deploy-opendlp-production:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  ssh opendlp-prod sudo -u opendlp just --justfile /var/lib/opendlp/justfile update

# build docker with the current code, copy the image to the preview server and run on hd.preview
deploy-preview-hd:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  echo "*** Building docker image ***"
  git show --no-patch --format='%cd %h' --date=format:'%Y-%m-%d' HEAD > backend/generated_version.txt
  docker build -t opendlp:hdpreview backend/
  # the double-s in pussh is NOT a typo
  echo "*** Pushing docker image to preview server ***"
  docker pussh opendlp:hdpreview opendlp-test
  echo "*** Restarting preview docker compose ***"
  ssh opendlp-test just --justfile /home/hamish/hdpreview/justfile update

# for hd.preview - reset the database with the one from the main demo instance
deploy-preview-hd-resetdb:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  ssh -t opendlp-test just --justfile /home/hamish/hdpreview/justfile resetdb

# build docker with the current code, copy the image to the preview server and run on hd2.preview
deploy-preview-hd2:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  echo "*** Building docker image ***"
  git show --no-patch --format='%cd %h' --date=format:'%Y-%m-%d' HEAD > backend/generated_version.txt
  docker build -t opendlp:hdpreview2 backend/
  # the double-s in pussh is NOT a typo
  echo "*** Pushing docker image to preview server ***"
  docker pussh opendlp:hdpreview2 opendlp-test
  echo "*** Restarting preview docker compose ***"
  ssh opendlp-test just --justfile /home/hamish/hdpreview2/justfile update

# for hd2.preview - reset the database with the one from the main demo instance
deploy-preview-hd2-resetdb:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  ssh -t opendlp-test just --justfile /home/hamish/hdpreview2/justfile resetdb

# build docker with the current code, copy the image to the preview server and run on gg.preview
deploy-preview-gg:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  echo "*** Building docker image ***"
  git show --no-patch --format='%cd %h' --date=format:'%Y-%m-%d' HEAD > backend/generated_version.txt
  docker build --platform linux/amd64 -t opendlp:ggpreview backend/
  # the double-s in pussh is NOT a typo
  echo "*** Pushing docker image to preview server ***"
  docker pussh opendlp:ggpreview opendlp-test
  echo "*** Restarting preview docker compose ***"
  ssh opendlp-test just --justfile /home/gergo/ggpreview/justfile update

# for gg.preview - reset the database with the one from the main demo instance
deploy-preview-gg-resetdb:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  ssh -t opendlp-test just --justfile /home/gergo/ggpreview/justfile resetdb

# build docker with the current code, copy the image to the preview server and run on gg.preview
deploy-preview-gg2:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  echo "*** Building docker image ***"
  git show --no-patch --format='%cd %h' --date=format:'%Y-%m-%d' HEAD > backend/generated_version.txt
  docker build --platform linux/amd64 -t opendlp:ggpreview2 backend/
  # the double-s in pussh is NOT a typo
  echo "*** Pushing docker image to preview server ***"
  docker pussh opendlp:ggpreview2 opendlp-test
  echo "*** Restarting preview docker compose ***"
  ssh opendlp-test just --justfile /home/gergo/ggpreview2/justfile update

# for gg.preview - reset the database with the one from the main demo instance
deploy-preview-gg2-resetdb:
  #!/usr/bin/env bash
  set -euxo pipefail
  if [ "${CLAUDECODE:-0}" == "1" ]; then
    echo "claude code is not allowed to deploy"
    exit 1
  fi
  ssh -t opendlp-test just --justfile /home/gergo/ggpreview2/justfile resetdb
