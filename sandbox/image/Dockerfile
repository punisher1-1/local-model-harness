# Runner image for python_run (ADR-003). Built on the sandbox host:
#   docker build -t harness-sandbox:py312 sandbox/image
#
# Besides Python it carries Terraform and ansible-lint, so the model can validate the
# infrastructure code it writes (iac_check.py). Runs have no network, so the Terraform
# providers and Ansible collections are downloaded here, at build time.
ARG TERRAFORM_VERSION=1.17.2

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

FROM python:3.12-slim
COPY requirements.txt ansible-collections.yml /tmp/
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && ansible-galaxy collection install --no-cache -r /tmp/ansible-collections.yml -p /usr/share/ansible/collections \
    && rm /tmp/requirements.txt /tmp/ansible-collections.yml \
    && useradd --uid 10001 --no-create-home --home-dir /work sandbox
COPY --from=terraform /usr/local/bin/terraform /usr/local/bin/terraform
COPY --from=terraform /opt/terraform /opt/terraform
COPY terraformrc /etc/terraformrc
# Into site-packages, because python -I ignores PYTHONPATH.
COPY iac_check.py /usr/local/lib/python3.12/site-packages/iac_check.py
ENV MPLBACKEND=Agg MPLCONFIGDIR=/work/.matplotlib PYTHONDONTWRITEBYTECODE=1 \
    TF_CLI_CONFIG_FILE=/etc/terraformrc CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 \
    ANSIBLE_COLLECTIONS_PATH=/usr/share/ansible/collections ANSIBLE_HOME=/work/.ansible \
    ANSIBLE_LOCAL_TEMP=/work/.ansible/tmp GOMAXPROCS=2
USER 10001
WORKDIR /work
CMD ["python", "-I", "-"]
