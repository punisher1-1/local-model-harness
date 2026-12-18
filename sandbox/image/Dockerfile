# Runner image for python_run (ADR-003). Built on the sandbox host:
#   docker build -t harness-sandbox:py312 sandbox/image
#
# Besides Python it carries Terraform and ansible-lint, so the model can validate the
# infrastructure code it writes (iac_check.py), and PSScriptAnalyzer, shellcheck and ruff
# for scripts (lint_check.py). Runs have no network, so the Terraform providers, Ansible
# collections and PowerShell are downloaded here, at build time.
ARG TERRAFORM_VERSION=1.17.2
# PowerShell LTS line. The checksums are the ones GitHub publishes for each release file;
# change them together with the versions.
ARG POWERSHELL_VERSION=7.6.11
ARG POWERSHELL_SHA256=8c0150127a24e1d2058b725d205fde9c64217934f9ff7bb1b5e14ccc68a2d798
ARG PSSCRIPTANALYZER_VERSION=1.25.0
ARG PSSCRIPTANALYZER_SHA256=14e634c828eb98efb9f40b2918ba90f139ed5eccdf663a2a747736d996995d60

FROM python:3.12-slim AS terraform
ARG TERRAFORM_VERSION
ADD https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip /tmp/terraform.zip
ADD https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_SHA256SUMS /tmp/SHA256SUMS
RUN cd /tmp && echo "$(grep '_linux_amd64.zip$' SHA256SUMS | cut -d' ' -f1)  terraform.zip" | sha256sum -c - \
    && python -m zipfile -e terraform.zip /usr/local/bin && chmod 755 /usr/local/bin/terraform
# One directory per provider set: a configuration can only ask for one version of each
# provider, and the AWS 5.x and 6.x lines are both in common use.
COPY terraform-providers/ /tmp/providers/
RUN mkdir -p /opt/terraform/plugin-cache && for set in /tmp/providers/*/; do \
      (cd "$set" && TF_PLUGIN_CACHE_DIR=/opt/terraform/plugin-cache terraform init -backend=false -input=false -no-color) || exit 1; \
    done && chmod -R a+rX /opt/terraform

FROM python:3.12-slim AS powershell
ARG POWERSHELL_VERSION
ARG POWERSHELL_SHA256
ARG PSSCRIPTANALYZER_VERSION
ARG PSSCRIPTANALYZER_SHA256
ADD https://github.com/PowerShell/PowerShell/releases/download/v${POWERSHELL_VERSION}/powershell-${POWERSHELL_VERSION}-linux-x64.tar.gz /tmp/powershell.tar.gz
ADD https://github.com/PowerShell/PSScriptAnalyzer/releases/download/${PSSCRIPTANALYZER_VERSION}/PSScriptAnalyzer.${PSSCRIPTANALYZER_VERSION}.nupkg /tmp/pssa.zip
RUN echo "${POWERSHELL_SHA256}  /tmp/powershell.tar.gz" | sha256sum -c - \
    && echo "${PSSCRIPTANALYZER_SHA256}  /tmp/pssa.zip" | sha256sum -c - \
    && mkdir -p /opt/powershell && tar -xzf /tmp/powershell.tar.gz -C /opt/powershell \
    && python -m zipfile -e /tmp/pssa.zip /opt/powershell/Modules/PSScriptAnalyzer \
    && chmod -R a+rX /opt/powershell && chmod 755 /opt/powershell/pwsh
COPY powershell_lint.ps1 trim_profiles.py /opt/powershell/
# The trial lint must find -Parallel. It also makes the rule write its union of the two
# profiles into the folder, which a run could not do (read-only).
RUN cd /opt/powershell && python trim_profiles.py Modules/PSScriptAnalyzer/compatibility_profiles lint-profiles \
    && rm -r trim_profiles.py Modules/PSScriptAnalyzer/compatibility_profiles \
    && mkdir /tmp/trial && echo '1 | ForEach-Object -Parallel { $_ }' > /tmp/trial/t.ps1 \
    && DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 POWERSHELL_TELEMETRY_OPTOUT=1 \
       ./pwsh -NoProfile -File powershell_lint.ps1 -Path /tmp/trial -Version 5.1 | grep "'Parallel' is not available" \
    && ls lint-profiles/union_*.json && chmod -R a+rX /opt/powershell

FROM python:3.12-slim
COPY requirements.txt ansible-collections.yml /tmp/
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && ansible-galaxy collection install --no-cache -r /tmp/ansible-collections.yml -p /usr/share/ansible/collections \
    && rm /tmp/requirements.txt /tmp/ansible-collections.yml \
    && useradd --uid 10001 --no-create-home --home-dir /work sandbox
COPY --from=terraform /usr/local/bin/terraform /usr/local/bin/terraform
COPY --from=terraform /opt/terraform /opt/terraform
COPY terraformrc /etc/terraformrc
COPY --from=powershell /opt/powershell /opt/powershell
RUN ln -s /opt/powershell/pwsh /usr/local/bin/pwsh
# Into site-packages, because python -I ignores PYTHONPATH.
COPY iac_check.py lint_check.py /usr/local/lib/python3.12/site-packages/
ENV MPLBACKEND=Agg MPLCONFIGDIR=/work/.matplotlib PYTHONDONTWRITEBYTECODE=1 \
    TF_CLI_CONFIG_FILE=/etc/terraformrc CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 \
    ANSIBLE_COLLECTIONS_PATH=/usr/share/ansible/collections ANSIBLE_HOME=/work/.ansible \
    ANSIBLE_LOCAL_TEMP=/work/.ansible/tmp GOMAXPROCS=2 \
    DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 POWERSHELL_TELEMETRY_OPTOUT=1 \
    POWERSHELL_UPDATECHECK=Off PSModuleAnalysisCachePath=/work/.psmodulecache
USER 10001
WORKDIR /work
CMD ["python", "-I", "-"]
