"""Offline Azure contract, adversarial observations and bounded collector failure tests."""

import copy
import importlib.util
import io
import json
import os
import subprocess
import sys
from collections.abc import Callable
from itertools import permutations
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
import pytest

from module10_ai.azure_contract import (
    ACR_PULL,
    REGION,
    TAGS,
    AzureConfig,
    arm_template,
    container,
    footprint,
    ingress,
    publication,
    reviewer_container,
    reviewer_ingress,
    reviewer_scale,
    scale,
)
from module10_ai.azure_verification import (
    VerificationError,
    subset,
    validate_reviewer_state,
    validate_state,
)

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "azure_deployment", ROOT / "scripts/azure_deployment.py")
assert spec and spec.loader
deployment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deployment)
CONFIG = AzureConfig("reviewa", "8.8.8.8/32")
DIGEST = "sha256:" + "a" * 64
REVIEWER_DIGEST = "sha256:" + "b" * 64
SUBSCRIPTION = str(uuid5(NAMESPACE_URL, "module10.synthetic.subscription"))
PRINCIPAL = str(uuid5(NAMESPACE_URL, "module10.synthetic.principal"))


def test_approved_identity_footprint() -> None:
    """The approved amendments add one pull identity, one assignment and one reviewer unit."""
    assert footprint() == {"resource_groups": 1, "registries": 1, "workspaces": 1,
                           "environments": 1, "container_apps": 1,
                           "reviewer_container_apps": 1, "user_assigned_identities": 1,
                           "registry_scoped_acrpull_assignments": 1}
    resources = arm_template(CONFIG)["resources"]
    identities = [r for r in resources if r["type"] ==
                  "Microsoft.ManagedIdentity/userAssignedIdentities"]
    roles = [r for r in resources if r["type"] == "Microsoft.Authorization/roleAssignments"]
    assert len(identities) == len(roles) == 1
    assert roles[0]["scope"] == (
        f"[resourceId('Microsoft.ContainerRegistry/registries', '{CONFIG.names['registry']}')]")
    assert roles[0]["properties"]["roleDefinitionId"].endswith(f"'{ACR_PULL}')]")
    api, reviewer = arm_template(CONFIG, DIGEST, REVIEWER_DIGEST)["resources"]
    assert len(api["identity"]["userAssignedIdentities"]) == 1
    assert api["properties"]["configuration"]["identitySettings"][0]["lifecycle"] == "None"
    assert len(reviewer["identity"]["userAssignedIdentities"]) == 1
    assert reviewer["properties"]["configuration"]["identitySettings"][0]["lifecycle"] == "None"
    assert reviewer["name"] == CONFIG.names["reviewer"]
    assert reviewer["properties"]["configuration"]["ingress"] == reviewer_ingress(
        CONFIG.reviewer_cidr)
    assert reviewer["properties"]["template"]["scale"] == reviewer_scale()


@pytest.mark.parametrize("change", ["broader-role", "second-identity", "password-auth"])
def test_approved_identity_boundary_rejects_expansion(change: str) -> None:
    """Approval cannot be interpreted as permission for runtime privileges or registry passwords."""
    state = observed()
    if change == "broader-role":
        state["roles"][0]["roleDefinitionId"] = "/synthetic-role/Contributor"
    elif change == "second-identity":
        state["app"]["identity"]["userAssignedIdentities"]["/synthetic-extra-identity"] = {}
    else:
        registry = state["app"]["properties"]["configuration"]["registries"][0]
        registry.update(username="synthetic-user", passwordSecretRef="synthetic-reference")
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


def observed() -> dict:
    """Build explicitly synthetic observations; never call Azure or emit cloud evidence."""
    names = CONFIG.names
    group_id = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/" + names["group"]
    state = {"group": {"name": names["group"], "id": group_id,
                       "tags": dict(TAGS), "location": REGION}, "inventory": []}
    kinds = {"registry": "Microsoft.ContainerRegistry/registries",
             "workspace": "Microsoft.OperationalInsights/workspaces",
             "environment": "Microsoft.App/managedEnvironments",
             "app": "Microsoft.App/containerApps",
             "reviewer": "Microsoft.App/containerApps",
             "identity": "Microsoft.ManagedIdentity/userAssignedIdentities"}
    for key, kind in kinds.items():
        state[key] = {"id": group_id + "/providers/" + kind + "/" + names[key],
                      "name": names[key], "location": REGION, "tags": dict(TAGS),
                      "properties": {"provisioningState": "Succeeded"}}
        state["inventory"].append({"name": names[key], "type": kind})
    registry = state["registry"]
    registry["sku"] = {"name": "Basic"}
    registry["properties"].update(adminUserEnabled=False, anonymousPullEnabled=False,
                                   loginServer=names["registry"] + ".azurecr.io")
    state["arm_auth"] = {"status": "enabled"}
    state["manifest"] = {"digest": DIGEST}
    workspace = state["workspace"]["properties"]
    workspace.update(sku={"name": "PerGB2018"}, retentionInDays=30,
                     workspaceCapping={"dailyQuotaGb": 0.1}, customerId="synthetic-workspace")
    state["environment"]["properties"].update(
        workloadProfiles=[{"name": "Consumption", "workloadProfileType": "Consumption"}],
        appLogsConfiguration={"destination": "log-analytics", "logAnalyticsConfiguration": {
            "customerId": "synthetic-workspace"}})
    identity = state["identity"]
    identity["properties"]["principalId"] = PRINCIPAL
    assignment = str(uuid5(NAMESPACE_URL, "module10.synthetic.assignment"))
    state["roles"] = [{"principalId": PRINCIPAL, "scope": registry["id"],
                       "principalType": "ServicePrincipal",
                       "id": registry["id"] + "/providers/Microsoft.Authorization/"
                             "roleAssignments/" + assignment,
                       "roleDefinitionId": f"/subscriptions/{SUBSCRIPTION}/providers/"
                                           "Microsoft.Authorization/roleDefinitions/" + ACR_PULL}]
    state["inherited_roles"] = copy.deepcopy(state["roles"])
    app = state["app"]
    app["identity"] = {"type": "UserAssigned", "userAssignedIdentities": {identity["id"]: {}}}
    settings = {"activeRevisionsMode": "Single", "maxInactiveRevisions": 2,
                "ingress": ingress(CONFIG.reviewer_cidr),
                "registries": [{"server": names["registry"] + ".azurecr.io",
                                "identity": identity["id"]}],
                "identitySettings": [{"identity": identity["id"], "lifecycle": "None"}]}
    settings["ingress"]["fqdn"] = names["app"] + ".synthetic.southcentralus.azurecontainerapps.io"
    template = {"containers": [container(CONFIG.image(DIGEST))], "scale": scale(),
                "terminationGracePeriodSeconds": 15}
    revision = names["app"] + "--synthetic"
    app["properties"].update(environmentId=state["environment"]["id"],
                              workloadProfileName="Consumption", configuration=settings,
                              template=template, latestRevisionName=revision,
                              latestReadyRevisionName=revision)
    state["revisions"] = [{"name": revision, "properties": {
        "active": True, "healthState": "Healthy", "runningState": "Running",
        "provisioningState": "Provisioned", "trafficWeight": 100,
        "template": copy.deepcopy(template)}}]
    reviewer = state["reviewer"]
    reviewer["identity"] = {"type": "UserAssigned",
                            "userAssignedIdentities": {identity["id"]: {}}}
    rsettings = {"activeRevisionsMode": "Single", "maxInactiveRevisions": 2,
                 "ingress": reviewer_ingress(CONFIG.reviewer_cidr),
                 "registries": [{"server": names["registry"] + ".azurecr.io",
                                 "identity": identity["id"]}],
                 "identitySettings": [{"identity": identity["id"], "lifecycle": "None"}]}
    rsettings["ingress"]["fqdn"] = (names["reviewer"] +
                                    ".synthetic.southcentralus.azurecontainerapps.io")
    rtemplate = {"containers": [reviewer_container(CONFIG.reviewer_image(REVIEWER_DIGEST))],
                 "scale": reviewer_scale(), "terminationGracePeriodSeconds": 15}
    rrevision = names["reviewer"] + "--synthetic"
    reviewer["properties"].update(environmentId=state["environment"]["id"],
                                  workloadProfileName="Consumption", configuration=rsettings,
                                  template=rtemplate, latestRevisionName=rrevision,
                                  latestReadyRevisionName=rrevision)
    state["reviewer_manifest"] = {"digest": REVIEWER_DIGEST}
    state["reviewer_revisions"] = [{"name": rrevision, "properties": {
        "active": True, "healthState": "Healthy", "runningState": "Running",
        "provisioningState": "Provisioned", "trafficWeight": 100,
        "template": copy.deepcopy(rtemplate)}}]
    return state


@pytest.mark.parametrize("suffix", ["", "a1234", "a" * 13, "123456", "UPPER1",
                                    "evil;rm", "$(whoami)", "a-bbbb", None])
def test_names_reject_untrusted(suffix: str) -> None:
    """Names cannot carry account IDs, commands or unsupported resource syntax."""
    with pytest.raises(ValueError):
        AzureConfig(suffix, "8.8.8.8/32")


@pytest.mark.parametrize("cidr", ["0.0.0.0/0", "8.8.8.0/24", "127.0.0.1/32",
                                  "10.1.1.1/32", "::/0", "8.8.8.8", "8.8.8.8;pwd", None])
def test_ingress_requires_public_single_reviewer(cidr: str) -> None:
    """The unauthenticated accepted API must not receive unrestricted public ingress."""
    with pytest.raises(ValueError):
        AzureConfig("reviewa", cidr)


@pytest.mark.parametrize("digest", ["latest", "sha256:abc", "sha256:" + "A" * 64,
                                    "sha256:" + "a" * 64 + ";pwd", None])
def test_digest_required(digest: str) -> None:
    """Tags, malformed identities and injected command strings fail offline."""
    with pytest.raises(ValueError):
        CONFIG.image(digest)


def test_arm_minimal_security_and_source_contract() -> None:
    """The two phases retain approved service, compute, probe, cost and identity boundaries."""
    foundation = arm_template(CONFIG)
    assert len(foundation["resources"]) == 5 and foundation["outputs"] == {}
    by_type = {r["type"]: r for r in foundation["resources"]}
    assert by_type["Microsoft.ContainerRegistry/registries"]["sku"] == {"name": "Basic"}
    assert not by_type["Microsoft.ContainerRegistry/registries"]["properties"]["adminUserEnabled"]
    workspace = by_type["Microsoft.OperationalInsights/workspaces"]["properties"]
    assert workspace["retentionInDays"] == 30
    assert workspace["workspaceCapping"]["dailyQuotaGb"] == 0.1
    role = by_type["Microsoft.Authorization/roleAssignments"]
    assert "Microsoft.ContainerRegistry/registries" in role["scope"]
    assert ACR_PULL in role["properties"]["roleDefinitionId"]
    logs = by_type["Microsoft.App/managedEnvironments"]["properties"]["appLogsConfiguration"]
    assert logs["destination"] == "log-analytics"
    assert logs["logAnalyticsConfiguration"]["sharedKey"].startswith("[listKeys(")
    app = arm_template(CONFIG, DIGEST, REVIEWER_DIGEST)
    assert len(app["resources"]) == 2 and app["outputs"] == {}
    props = app["resources"][0]["properties"]
    assert props["configuration"]["identitySettings"][0]["lifecycle"] == "None"
    assert props["template"]["scale"] == scale()
    service = props["template"]["containers"][0]
    assert service["resources"] == {"cpu": 0.25, "memory": "0.5Gi"}
    assert "command" not in service and "env" not in service
    assert [(p["type"], p["httpGet"]["path"]) for p in service["probes"]] == [
        ("Startup", "/health/ready"), ("Readiness", "/health/ready"), ("Liveness", "/health/live")]
    assert props["configuration"]["ingress"] == ingress(CONFIG.reviewer_cidr)
    reviewer = app["resources"][1]["properties"]
    reviewer_service = reviewer["template"]["containers"][0]
    assert reviewer_service["resources"] == {"cpu": 0.5, "memory": "1Gi"}
    assert "command" not in reviewer_service and "env" not in reviewer_service
    assert [(p["type"], p["httpGet"]["path"], p["httpGet"]["port"]) for p
            in reviewer_service["probes"]] == [
        ("Startup", "/_stcore/health", 8501), ("Readiness", "/_stcore/health", 8501),
        ("Liveness", "/_stcore/health", 8501)]
    assert reviewer["configuration"]["ingress"] == reviewer_ingress(CONFIG.reviewer_cidr)
    assert reviewer["template"]["scale"] == reviewer_scale()
    with pytest.raises(ValueError):
        arm_template(CONFIG, DIGEST)
    with pytest.raises(ValueError):
        arm_template(CONFIG, None, REVIEWER_DIGEST)
    serialized = json.dumps(app) + json.dumps(foundation)
    assert "/subscriptions/" not in serialized and "passwordSecretRef" not in serialized
    assert "Microsoft.Compute" not in serialized and "Microsoft.Network" not in serialized
    assert CONFIG.names == AzureConfig("reviewa", "1.1.1.1/32").names


def test_fixture_state_is_only_validation() -> None:
    """Synthetic state validation returns a hostname, never a genuine-cloud manifest."""
    result = validate_state(CONFIG, DIGEST, observed(), SUBSCRIPTION)
    assert isinstance(result, str) and result.endswith("azurecontainerapps.io")
    assert not subset(True, 1) and not subset([1, 2], [1])



@pytest.mark.parametrize("transport", ["http", "Http"])
def test_approved_transport_representations(transport: str) -> None:
    """Only observation interpretation changes; contract and raw state stay intact."""
    state = observed()
    state["app"]["properties"]["configuration"]["ingress"]["transport"] = transport
    original = copy.deepcopy(state)
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION).endswith("azurecontainerapps.io")
    assert state == original
    assert ingress(CONFIG.reviewer_cidr)["transport"] == "http"
    assert not subset({"transport": "Http"}, {"transport": "http"})


@pytest.mark.parametrize("transport", [
    "HTTP", "hTtp", "httP", " http", "http ", "Http\n", "http\t", "http\x00",
    "https", "tcp", "auto", "http2", "unknown", "", None, True, 1, [], {}, ["Http"],
])
def test_transport_observations_fail_closed(transport: object) -> None:
    """Exact allowlisting rejects near matches, other modes and malformed types."""
    state = observed()
    state["app"]["properties"]["configuration"]["ingress"]["transport"] = transport
    with pytest.raises(VerificationError, match="approved HTTP transport"):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("field", list(ingress(CONFIG.reviewer_cidr)))
def test_transport_alias_requires_complete_ingress(field: str) -> None:
    """The approved spelling cannot compensate for any missing contract field."""
    state = observed()
    target = state["app"]["properties"]["configuration"]["ingress"]
    target["transport"] = "Http"
    del target[field]
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("value", [None, [], ["malformed"], "Http", True, 8000])
def test_malformed_ingress_fails_closed(value: object) -> None:
    """An ingress observation must be a mapping before transport interpretation."""
    state = observed()
    state["app"]["properties"]["configuration"]["ingress"] = value
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("field,value", [
    ("external", False), ("targetPort", 80), ("targetPort", "8000"),
    ("allowInsecure", True), ("allowInsecure", 0),
    ("traffic", []), ("traffic", [{"latestRevision": True, "weight": 99}]),
    ("ipSecurityRestrictions", []),
    ("ipSecurityRestrictions", [{"name": "reviewer", "action": "Allow",
                                 "ipAddressRange": "0.0.0.0/0"}]),
    ("ipSecurityRestrictions", [{"name": "reviewer", "action": "Deny",
                                 "ipAddressRange": CONFIG.reviewer_cidr}]),
    ("ipSecurityRestrictions", ingress(CONFIG.reviewer_cidr)["ipSecurityRestrictions"] * 2),
    ("additionalPortMappings", [{"external": True, "targetPort": 9000}]),
    ("customDomains", [{"name": "synthetic.invalid"}]),
])
def test_transport_alias_preserves_ingress_security(field: str, value: object) -> None:
    """HTTP representation equivalence grants no additional ingress exposure."""
    state = observed()
    target = state["app"]["properties"]["configuration"]["ingress"]
    target.update(transport="Http")
    target[field] = value
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


RESOURCE_KEYS = ("registry", "workspace", "environment", "app", "reviewer", "identity")


@pytest.mark.parametrize("resource", ("group", *RESOURCE_KEYS))
@pytest.mark.parametrize("location", [REGION, "South Central US"])
def test_approved_region_representations(resource: str, location: str) -> None:
    """Every Azure resource observation accepts exactly the approved region aliases."""
    state = observed()
    state[resource]["location"] = location
    original = copy.deepcopy(state)
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION).endswith("azurecontainerapps.io")
    assert state == original  # Canonicalization must not rewrite raw observations.


@pytest.mark.parametrize("resource", ("group", *RESOURCE_KEYS))
@pytest.mark.parametrize("location", [
    "eastus", "East US", "southcentralus2", "South Central US EUAP",
    "prefixsouthcentralus", "southcentralus/", "SOUTHCENTRALUS", "south central us",
    " South Central US", "South Central US ", "South  Central US", "South\tCentral US",
    "South\u00a0Central US", "southcentralus\n", "South Central US\x00", "", "unknown",
    None, True, 1, [], {}, [REGION],
])
def test_region_observations_fail_closed(resource: str, location: object) -> None:
    """Other regions, near matches, Unicode, whitespace and malformed types fail closed."""
    state = observed()
    state[resource]["location"] = location
    with pytest.raises(VerificationError, match="approved South Central US region"):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("resource", RESOURCE_KEYS)
@pytest.mark.parametrize("field", ["id", "name", *TAGS])
@pytest.mark.parametrize("damage", ["wrong", "missing"])
def test_region_alias_preserves_resource_ownership(resource: str, field: str, damage: str) -> None:
    """Display-name locations cannot bypass any resource ID, name or required tag gate."""
    state = observed()
    for key in RESOURCE_KEYS:
        state[key]["location"] = "South Central US"
    target = state[resource]["tags"] if field in TAGS else state[resource]
    if damage == "missing":
        del target[field]
    elif field == "id":
        target[field] = target[field].replace(SUBSCRIPTION, PRINCIPAL)
    else:
        target[field] = "synthetic-foreign"
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("path,value", [
    (("group", "tags", "module"), "09"),
    (("registry", "sku", "name"), "Premium"),
    (("registry", "properties", "adminUserEnabled"), True),
    (("manifest", "digest"), "sha256:" + "b" * 64),
    (("arm_auth", "status"), "disabled"),
    (("workspace", "properties", "retentionInDays"), 365),
    (("workspace", "properties", "workspaceCapping", "dailyQuotaGb"), -1),
    (("environment", "properties", "appLogsConfiguration", "destination"), "none"),
    (("environment", "properties", "zoneRedundant"), True),
    (("roles", 0, "scope"), "/synthetic-account"),
    (("roles", 0, "roleDefinitionId"), "/Owner"),
    (("app", "properties", "configuration", "ingress", "allowInsecure"), True),
    (("app", "properties", "configuration", "ingress", "fqdn"), "localhost"),
    (("app", "properties", "configuration", "secrets"), [{"value": "sensitive"}]),
    (("app", "properties", "configuration", "identitySettings", 0, "lifecycle"), "All"),
    (("app", "properties", "template", "scale", "minReplicas"), 1),
    (("app", "properties", "template", "scale", "maxReplicas"), 3),
    (("app", "properties", "template", "containers", 0, "image"), "public:latest"),
    (("app", "properties", "template", "containers", 0, "env"), [{"name": "API_KEY"}]),
    (("app", "properties", "template", "containers", 0, "command"), ["bash"]),
    (("app", "properties", "template", "containers", 0, "resources", "cpu"), 1),
    (("app", "properties", "template", "containers", 0, "probes", 0, "httpGet", "path"), "/"),
    (("revisions", 0, "properties", "healthState"), "Unhealthy"),
    (("revisions", 0, "properties", "active"), False),
    (("app", "properties", "latestReadyRevisionName"), "other"),
])
@pytest.mark.parametrize("transport", ["http", "Http"])
def test_observation_drift_fails_closed(path: tuple, value: object, transport: str) -> None:
    """Resource, cost, identity, ingress, image, runtime and revision deviations cannot pass."""
    state = observed()
    state["app"]["properties"]["configuration"]["ingress"]["transport"] = transport
    target = state
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(VerificationError) as error:
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert "sensitive" not in str(error.value)


@pytest.mark.parametrize("missing", ["app", "reviewer", "registry", "workspace", "roles",
                                     "inventory"])
def test_missing_observation(missing: str) -> None:
    """Incomplete or incompatible Azure responses retain an actionable causal failure."""
    state = observed()
    del state[missing]
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


def test_extra_resources_and_authority_fail() -> None:
    """Foreign resources and extra inherited privileges prevent group acceptance."""
    state = observed()
    state["inventory"].append({"name": "foreign", "type": "Microsoft.Compute/virtualMachines"})
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    state = observed()
    state["roles"].append(copy.deepcopy(state["roles"][0]))
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


def test_reviewer_state_validates_and_returns_console_host() -> None:
    """The separate reviewer unit validates fail-closed and yields its safe hostname."""
    result = validate_reviewer_state(CONFIG, observed(), SUBSCRIPTION, REVIEWER_DIGEST)
    assert result == (CONFIG.names["reviewer"]
                      + ".synthetic.southcentralus.azurecontainerapps.io")
    assert isinstance(result, str) and "m10-ui-" in result


def state_identity() -> str:
    """Return the synthetic identity resource ID for registry-password fixtures."""
    return (f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{CONFIG.names['group']}/providers/"
            "Microsoft.ManagedIdentity/userAssignedIdentities/" + CONFIG.names["identity"])


@pytest.mark.parametrize("damage,path,value", [
    ("image", ("template", "containers", 0, "image"), "public:latest"),
    ("wrong-image", ("template", "containers", 0, "image"), CONFIG.image(DIGEST)),
    ("ingress-open", ("configuration", "ingress", "ipSecurityRestrictions"),
     [{"name": "reviewer", "action": "Allow", "ipAddressRange": "0.0.0.0/0"}]),
    ("ingress-insecure", ("configuration", "ingress", "allowInsecure"), True),
    ("ingress-port", ("configuration", "ingress", "targetPort"), 8000),
    ("scale-min", ("template", "scale", "minReplicas"), 0),
    ("scale-max", ("template", "scale", "maxReplicas"), 2),
    ("env-override", ("template", "containers", 0, "env"), [{"name": "KEY"}]),
    ("probe-path", ("template", "containers", 0, "probes", 0, "httpGet", "path"), "/"),
    ("probes-missing", ("template", "containers", 0, "probes"), []),
    ("idle", ("running", "runningState"), "ScaledToZero"),
    ("unhealthy", ("running", "healthState"), "Unhealthy"),
    ("traffic", ("running", "trafficWeight"), 99),
    ("inactive-count", ("extra-active", None), None),
    ("secrets", ("configuration", "secrets"), [{"value": "sensitive"}]),
    ("identity", ("identity", "userAssignedIdentities"), {"/synthetic-extra": {}}),
    ("registry-password", ("configuration", "registries"), [
        {"server": CONFIG.names["registry"] + ".azurecr.io", "identity": state_identity(),
         "username": "synthetic", "passwordSecretRef": "synthetic-ref"}]),
    ("ready-revision", ("latestReadyRevisionName",), "other"),
    ("provisioning", ("provisioning",), "Deploying"),
])
def test_reviewer_state_fail_closed(damage: str, path: tuple, value: object) -> None:
    """Reviewer configuration drift, privilege and idle-state deviations cannot pass."""
    state = observed()
    reviewer = state["reviewer"]
    if damage == "idle" or damage == "unhealthy" or damage == "traffic":
        state["reviewer_revisions"][0]["properties"][path[-1]] = value
    elif damage == "inactive-count":
        state["reviewer_revisions"].append(copy.deepcopy(state["reviewer_revisions"][0]))
    elif damage == "provisioning":
        reviewer["properties"]["provisioningState"] = value
    elif damage == "ready-revision":
        reviewer["properties"]["latestReadyRevisionName"] = value
    elif damage == "registry-password":
        reviewer["properties"]["configuration"]["registries"] = value
    elif damage == "identity":
        reviewer["identity"]["userAssignedIdentities"] = value
    else:
        target = reviewer["properties"]
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    with pytest.raises(VerificationError) as error:
        validate_reviewer_state(CONFIG, state, SUBSCRIPTION, REVIEWER_DIGEST)
    assert "sensitive" not in str(error.value)


def test_reviewer_manifest_digest_mismatch_fails() -> None:
    """The reviewer acceptance binds the deployed image to the reviewed digest."""
    state = observed()
    state["reviewer_manifest"]["digest"] = "sha256:" + "c" * 64
    with pytest.raises(VerificationError):
        validate_reviewer_state(CONFIG, state, SUBSCRIPTION, REVIEWER_DIGEST)
    with pytest.raises(VerificationError):
        validate_reviewer_state(CONFIG, state, SUBSCRIPTION, DIGEST)


@pytest.mark.parametrize("command", [("group", "delete"), ("deployment", "group", "create"),
                                     ("acr", "login"), ("provider", "register")])
def test_collector_cannot_mutate(command: tuple[str, ...], monkeypatch: pytest.MonkeyPatch) -> None:
    """Unknown and privileged commands fail before process execution or credential inspection."""
    monkeypatch.setattr(deployment.subprocess, "run", lambda *a, **kw: pytest.fail("CLI reached"))
    with pytest.raises(VerificationError, match="forbidden"):
        deployment.az_read(command, subscription=SUBSCRIPTION, label="group-observation")


@pytest.mark.parametrize("result", [subprocess.CompletedProcess([], 1, "sensitive", "sensitive"),
                                    subprocess.CompletedProcess([], 0, "not-json", ""),
                                    subprocess.CompletedProcess([], 0, "x" * 1_048_577, "")])
def test_cli_boundary_minimizes_errors(result: subprocess.CompletedProcess,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Failed, incompatible or oversized CLI observations do not leak raw diagnostics."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    monkeypatch.setattr(deployment.subprocess, "run", lambda *a, **kw: result)
    with pytest.raises(VerificationError) as error:
        deployment.az_read(("group", "show"), "--name", CONFIG.names["group"],
                           subscription=SUBSCRIPTION, label="group-observation")
    assert "sensitive" not in str(error.value)


def test_cli_timeout_and_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """Timeouts are causal and fixed commands disable automatic extension installs."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")

    def run(command: list[str], **kwargs: object) -> None:
        assert kwargs["timeout"] == 90 and kwargs["capture_output"] is True
        assert kwargs["env"]["AZURE_EXTENSION_USE_DYNAMIC_INSTALL"] == "no"
        raise subprocess.TimeoutExpired(command, 90, output="sensitive")

    monkeypatch.setattr(deployment.subprocess, "run", run)
    with pytest.raises(VerificationError) as error:
        deployment.az_read(("group", "show"), subscription=SUBSCRIPTION, label="group-observation")
    assert isinstance(error.value.__cause__, subprocess.TimeoutExpired)
    assert "(group-observation) failed at the process/JSON stage" in str(error.value)
    assert "sensitive" not in str(error.value)


OPERATION_LABELS = {
    "group-observation": ("group", "show"),
    "resource-inventory": ("resource", "list"),
    "registry-resource": ("rest",),
    "workspace-resource": ("rest",),
    "environment-resource": ("rest",),
    "app-resource": ("rest",),
    "reviewer-resource": ("rest",),
    "identity-resource": ("rest",),
    "acr-arm-auth": ("acr", "config", "authentication-as-arm", "show"),
    "acr-manifest-metadata": ("acr", "manifest", "show-metadata"),
    "role-assignments-all": ("role", "assignment", "list"),
    "role-assignments-inherited": ("role", "assignment", "list"),
    "containerapp-revisions": ("containerapp", "revision", "list"),
    "containerapp-reviewer-revisions": ("containerapp", "revision", "list"),
    "monitor-log-analytics": ("monitor", "log-analytics", "query"),
}


@pytest.mark.parametrize(("label", "command"), sorted(OPERATION_LABELS.items()))
def test_azure_read_operation_labels_are_complete(label: str, command: tuple[str, ...]) -> None:
    """Every source-controlled operation label maps to an exact allowlisted read."""
    assert label in deployment.READ_LABELS
    assert command in deployment.READ_COMMANDS
    assert len(deployment.READ_LABELS) == len(set(deployment.READ_LABELS)) == 15


@pytest.mark.parametrize("label", sorted(OPERATION_LABELS))
def test_azure_read_failure_names_the_operation(
        label: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A nonzero CLI exit attributes the fixed operation and never reflects runtime data."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    hostile = ("dns-token=" + SUBSCRIPTION + "; resource " + CONFIG.names["group"]
               + "; raw path C:/hostile; azure session expired")
    monkeypatch.setattr(deployment.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(
                            command, 1, "", hostile))
    with pytest.raises(VerificationError) as error:
        deployment.az_read(OPERATION_LABELS[label], *RESOURCE_URI_BY_LABEL.get(label, ()),
                           subscription=SUBSCRIPTION, label=label,
                           arm_resource=RESOURCE_IDENTITY_BY_LABEL.get(label))
    assert str(error.value) == (
        f"Azure read ({label}) failed; inspect access, extensions and resource state.")
    for leak in (SUBSCRIPTION, CONFIG.names["group"], CONFIG.names["registry"],
                 CONFIG.names["app"], "hostile", "raw path", "token", "rm -rf"):
        assert leak not in str(error.value)


def test_azure_read_rejects_unapproved_identity_or_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    """Labels and phases are finite application-owned identities, never free text."""
    monkeypatch.setattr(deployment.shutil, "which", lambda *a: pytest.fail("CLI reached"))
    for identity in ("", "evil;rm", "group-observation ", "monitoor-log-analytics"):
        with pytest.raises(VerificationError, match="approved operation identity"):
            deployment.az_read(("group", "show"), subscription=SUBSCRIPTION, label=identity)
    with pytest.raises(VerificationError, match="approved verification phase"):
        deployment.az_read(("group", "show"), subscription=SUBSCRIPTION,
                           label="group-observation", phase="attacker-phase")


def test_azure_read_phase_attribution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase-bearing diagnostics distinguish collection and monitor work deterministically."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    monkeypatch.setattr(deployment.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", ""))
    for phase in ("initial-collection", "monitor-receipt", "final-drift-check"):
        with pytest.raises(VerificationError) as error:
            deployment.az_read(("group", "show"), subscription=SUBSCRIPTION,
                               label="group-observation", phase=phase)
        assert str(error.value) == (f"Azure read (group-observation during {phase}) failed; "
                                    "inspect access, extensions and resource state.")


def test_monitor_failure_is_distinguishable_from_collection(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    """A Monitor receipt failure carries the monitor phase while collection stays attributed."""
    real_az_read = deployment.az_read
    monkeypatch.setattr(deployment, "az_read", collector_double(observed(), []))

    def staging(command: tuple[str, ...], *args: str, label: str, subscription: str,
                phase: str = "",
                arm_resource: tuple[str, str, str] | None = None) -> object:
        if label == "monitor-log-analytics":
            monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
            monkeypatch.setattr(deployment.subprocess, "run",
                                lambda call, **kw: subprocess.CompletedProcess(call, 3, "",
                                                                              "raw"))
            return real_az_read(command, *args, subscription=subscription,
                                label=label, phase=phase,
                                arm_resource=arm_resource)
        return collector_double(observed(), [])(command, *args, label=label,
                                                subscription=subscription, phase=phase,
                                                arm_resource=arm_resource)

    monkeypatch.setattr(deployment, "az_read", staging)
    monkeypatch.setattr(deployment, "https_checks", lambda *a: None)
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: None)
    with pytest.raises(VerificationError) as error:
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    message = str(error.value)
    assert "(monitor-log-analytics during monitor-receipt) failed" in message
    assert "group-observation" not in message
    assert "raw" not in message and SUBSCRIPTION not in message


def test_final_drift_collection_failure_is_distinguishable(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A final drift-phase read names its operation and phase distinctly from initial work."""
    real_az_read = deployment.az_read
    double = collector_double(observed(), [])
    calls = []

    def staging(command: tuple[str, ...], *args: str, label: str, subscription: str,
                phase: str = "",
                arm_resource: tuple[str, str, str] | None = None) -> object:
        calls.append((label, phase))
        if phase == "final-drift-check" and label == "resource-inventory":
            monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
            monkeypatch.setattr(deployment.subprocess, "run",
                                lambda call, **kw: subprocess.CompletedProcess(call, 2, "", ""))
            return real_az_read(command, *args, subscription=subscription,
                                label=label, phase=phase,
                                arm_resource=arm_resource)
        return double(command, *args, label=label, subscription=subscription, phase=phase,
                       arm_resource=arm_resource)

    monkeypatch.setattr(deployment, "az_read", staging)
    monkeypatch.setattr(deployment, "https_checks", lambda *a: None)
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: None)
    with pytest.raises(VerificationError) as error:
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    message = str(error.value)
    assert "(resource-inventory during final-drift-check) failed" in message
    assert ("resource-inventory", "monitor-receipt") not in calls
    assert calls.count(("resource-inventory", "initial-collection")) == 1
    assert calls.count(("resource-inventory", "final-drift-check")) == 1


def test_monitor_query_is_correlated_and_minimized() -> None:
    """KQL scopes fresh traffic to app/revision and returns fixed aggregates only."""
    request_id = "b" * 32
    query = deployment.monitor_query(CONFIG.names["app"], CONFIG.names["app"] + "--synthetic",
                                     request_id)
    assert request_id not in query and "ago(10m)" in query
    assert "project successes, failures" in query and "project Log_s" not in query
    with pytest.raises(VerificationError):
        deployment.monitor_query(CONFIG.names["app"], "evil' | take 10", request_id)


def test_monitor_query_is_a_single_clause_conjunction() -> None:
    """Every accepted receipt predicate rides in one where clause, unchanged.

    Step 435 observed an empty aggregate from the multi-clause formulation and
    the qualifying successes=2/failures=1 aggregate from a single conjunction;
    the cause was not established. In Step 439.2 both formulations qualified when
    replayed on recorded runs with a widened time window, so a persistent
    query-engine defect is not established; response caching is a likely but
    unproven explanation. This pins the accepted formulation: the same
    correlation, revision, schema and time predicates in one clause, the same
    countif aggregates and the same minimized projection.
    """
    request_id = "b" * 32
    app = CONFIG.names["app"]
    revision = app + "--synthetic"
    query = deployment.monitor_query(app, revision, request_id)
    assert query.count("| where ") == 1
    assert query.index("| extend record=parse_json(Log_s)") < query.index("| where ")
    where = query[query.index("| where "):query.index("| summarize")]
    for predicate in ("TimeGenerated > ago(10m)",
                      f"ContainerAppName_s == '{app}'",
                      f"RevisionName_s == '{revision}'",
                      "tostring(record.correlation_id) == '"
                      + deployment.correlation_id(request_id) + "'",
                      "toint(record.schema_version) == 1"):
        assert predicate in where
    assert ("successes=countif(record.event == 'http.completed' "
            "and record.status == 'success')") in query
    assert ("failures=countif(record.event == 'http.completed' "
            "and record.status == 'failure')") in query
    assert query.index("| summarize") < query.index("| project successes, failures")
    assert request_id not in query
    with pytest.raises(VerificationError):
        deployment.monitor_query(app, "evil' | take 10", request_id)
    with pytest.raises(VerificationError):
        deployment.monitor_query(app, revision, "not-a-digest")


@pytest.mark.parametrize("failure", ["state", "http", "monitor", "drift"])
def test_verifier_no_success_on_required_failure(failure: str,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """Every stage failure prevents construction of genuine-cloud success metadata."""
    calls = []

    def collect(*args: object, **kwargs: object) -> dict:
        state = observed()
        calls.append("collect")
        if failure == "state" or (failure == "drift" and len(calls) > 1):
            state["app"]["properties"]["template"]["scale"]["maxReplicas"] = 3
        return state

    def http(*args: object) -> None:
        if failure == "http":
            raise VerificationError("HTTP failed")

    monkeypatch.setattr(deployment, "collect", collect)
    monkeypatch.setattr(deployment, "https_checks", http)
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: None)
    monkeypatch.setattr(deployment, "az_read", lambda *args, **kwargs:
                        [] if failure == "monitor" else [{"successes": 2, "failures": 1}])
    monkeypatch.setattr(deployment.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(deployment, "cloud_evidence", lambda *args: pytest.fail("false success"))
    with pytest.raises(VerificationError):
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([{"successes": 2, "failures": 1}], True),
        ([{"successes": "2", "failures": "1"}], True),
        ([{"successes": "0002", "failures": "01"}], True),
        ([{"successes": "1", "failures": "1"}], False),
        ([{"successes": "2", "failures": "0"}], False),
        ([{"successes": True, "failures": 1}], False),
        ([{"successes": 2.0, "failures": 1}], False),
        ([{"successes": "-2", "failures": "1"}], False),
        ([{"successes": "+2", "failures": "1"}], False),
        ([{"successes": " 2", "failures": "1"}], False),
        ([{"successes": "2.0", "failures": "1"}], False),
        ([{"successes": "\u00b2", "failures": "1"}], False),
        ([{"successes": "2", "failures": None}], False),
        ([{"successes": "2"}], False),
        ([], False),
        ([{"successes": "2", "failures": "1"}] * 2, False),
        ({"successes": "2", "failures": "1"}, False),
    ],
)
def test_monitor_receipt_accepts_only_valid_counts(
    rows: object, expected: bool
) -> None:
    """Accept Azure decimal count strings without weakening receipt validation."""
    assert deployment._monitor_receipt_satisfied(rows) is expected


def test_monitor_retry_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bound ingestion lag to six queries and five sleeps without repeating HTTP traffic.

    Exhaustion fails closed, and the six polls differ from the accepted query
    only by their attempt-numbered comment, so none repeats another's text.
    """
    queries, sleeps, http_calls, health_calls = [], [], [], []
    monkeypatch.setattr(deployment, "collect", lambda *args, **kwargs: observed())
    monkeypatch.setattr(deployment, "https_checks", lambda *args: http_calls.append(args))
    monkeypatch.setattr(deployment, "reviewer_health_check", health_calls.append)
    monkeypatch.setattr(deployment, "az_read", lambda *args, **kwargs: queries.append(args) or [])
    monkeypatch.setattr(deployment.time, "sleep", lambda seconds: sleeps.append(seconds))
    with pytest.raises(VerificationError, match="receipt missing"):
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    assert len(queries) == 6 and sleeps == [20] * 5 and len(http_calls) == 1
    assert len(health_calls) == 1
    base = deployment.monitor_query(
        CONFIG.names["app"], CONFIG.names["app"] + "--synthetic", http_calls[0][1])
    assert "//" not in base and "\n" not in base
    polled = [args[args.index("--analytics-query") + 1] for args in queries]
    assert polled == [f"{base} // receipt-poll={number}" for number in range(1, 7)]


def receipt(successes: int, failures: int) -> list[dict[str, str]]:
    """Build one synthetic aggregate row in Azure's decimal-string representation."""
    return [{"successes": str(successes), "failures": str(failures)}]


class CachingMonitor:
    """Deterministic double of the Monitor CLI process behind the real ``az_read``.

    A reply is reused for byte-identical query text for ``TTL`` seconds of fake
    time, modelling the service response cache. Only the CLI process, clock and
    non-Monitor stages are replaced; argv construction, reply parsing, the retry
    loop and the receipt gate are the implementation's own.
    """

    TTL = 120.0
    CALL_SECONDS = 1.5

    def __init__(self, monkeypatch: pytest.MonkeyPatch,
                 backend: Callable[[float], list]) -> None:
        """Install the double; ``backend`` supplies fresh rows for a fake time."""
        self.backend = backend
        self.clock = 0.0
        self.cache: dict[str, tuple[float, list]] = {}
        self.argv: list[list[str]] = []
        self.sleeps: list[float] = []
        self.http_calls: list[tuple] = []
        self.health_calls: list[str] = []
        self.collections: list[str] = []
        monkeypatch.setattr(deployment, "collect", self.collect)
        monkeypatch.setattr(deployment, "https_checks", lambda *a: self.http_calls.append(a))
        monkeypatch.setattr(deployment, "reviewer_health_check", self.health_calls.append)
        monkeypatch.setattr(deployment.time, "sleep", self.sleep)
        monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
        monkeypatch.setattr(deployment.subprocess, "run", self.run)

    def collect(self, *args: object, **kwargs: object) -> dict:
        """Return synthetic observations while recording the verification phase."""
        self.collections.append(str(kwargs.get("phase", "initial-collection")))
        return observed()

    def sleep(self, seconds: float) -> None:
        """Advance fake time instead of waiting."""
        self.sleeps.append(seconds)
        self.clock += seconds

    def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        """Answer one Monitor CLI call, reusing the cached reply for identical text."""
        self.argv.append(argv)
        text = argv[argv.index("--analytics-query") + 1]
        stored = self.cache.get(text)
        if stored is None or self.clock - stored[0] >= self.TTL:
            stored = self.cache[text] = (self.clock, self.backend(self.clock))
        self.clock += self.CALL_SECONDS
        return subprocess.CompletedProcess(argv, 0, json.dumps(stored[1]), "")

    def texts(self) -> list[str]:
        """Return the query text of every Monitor call in order."""
        return [argv[argv.index("--analytics-query") + 1] for argv in self.argv]


def test_caching_monitor_double_reuses_identical_text_only(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Guard the double itself: without a stale reply the recovery tests would be vacuous."""
    double = CachingMonitor(monkeypatch,
                            lambda now: receipt(2, 1) if now >= 5 else receipt(0, 0))

    def ask(text: str) -> object:
        return deployment.az_read(
            ("monitor", "log-analytics", "query"), "--analytics-query", text,
            subscription=SUBSCRIPTION, label="monitor-log-analytics", phase="monitor-receipt")

    assert ask("synthetic") == receipt(0, 0)
    double.clock = 30.0
    assert ask("synthetic") == receipt(0, 0)
    assert ask("synthetic // distinct") == receipt(2, 1)
    double.clock = CachingMonitor.TTL + 1
    assert ask("synthetic") == receipt(2, 1)


@pytest.mark.parametrize(("available_after", "polls"), [(5, 2), (45, 4), (105, 6)])
def test_monitor_receipt_recovers_after_an_early_empty_reply(
        available_after: int, polls: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Telemetry arriving after the first poll is seen within the unchanged retry budget.

    Success stops polling at once, adds no application request, and every poll
    keeps the exact allowlisted argv, window and subscription binding.
    """
    double = CachingMonitor(
        monkeypatch,
        lambda now: receipt(2, 1) if now >= available_after else receipt(0, 0))
    evidence = deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    assert evidence["checks"]["azure_monitor_receipt"] == "passed"
    assert len(double.argv) == polls and double.sleeps == [20] * (polls - 1)
    assert len(double.http_calls) == 1 and len(double.health_calls) == 1
    assert double.collections == ["initial-collection", "final-drift-check"]
    base = deployment.monitor_query(
        CONFIG.names["app"], CONFIG.names["app"] + "--synthetic", double.http_calls[0][1])
    for number, argv in enumerate(double.argv, start=1):
        assert argv == [
            "az", "monitor", "log-analytics", "query", "--workspace", "synthetic-workspace",
            "--analytics-query", f"{base} // receipt-poll={number}", "--timespan", "PT10M",
            "--subscription", SUBSCRIPTION, "--only-show-errors", "--output", "json"]


@pytest.mark.parametrize(
    ("replies", "accepted_at"),
    [
        ([receipt(2, 1)], 1),
        ([[], receipt(1, 1), receipt(2, 0), receipt(2, 1)], 4),
        ([receipt(1, 1)] * 3 + [receipt(2, 0)] * 3, None),
        ([receipt(2, 1) * 2] * 6, None),
    ],
)
def test_monitor_receipt_requires_both_thresholds_before_acceptance(
        replies: list, accepted_at: int | None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fresh sub-threshold or multi-row replies never pass; exhaustion fails closed."""
    remaining = iter(replies)
    double = CachingMonitor(monkeypatch, lambda now: next(remaining))
    if accepted_at is None:
        monkeypatch.setattr(deployment, "cloud_evidence", lambda *a: pytest.fail("false success"))
        with pytest.raises(VerificationError, match="receipt missing"):
            deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
        assert len(double.argv) == 6 and double.sleeps == [20] * 5
        assert double.collections == ["initial-collection"]
    else:
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
        assert len(double.argv) == accepted_at
        assert double.sleeps == [20] * (accepted_at - 1)
    assert len(double.http_calls) == 1 and len(double.health_calls) == 1


def test_monitor_poll_texts_never_repeat_across_verifications(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Attempt numbers repeat between runs, but the per-run digest keeps text distinct."""
    double = CachingMonitor(monkeypatch, lambda now: receipt(0, 0))
    for _ in range(2):
        with pytest.raises(VerificationError, match="receipt missing"):
            deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    assert len(double.texts()) == len(set(double.texts())) == 12


@pytest.mark.parametrize("bad", ["redirect", "schema", "determinism", "rejection", "large"])
def test_https_failures(bad: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirects, altered output, unsafe rejection and response growth fail acceptance."""
    original = httpx.AsyncClient
    request_id = "b" * 32

    def respond(request: httpx.Request) -> httpx.Response:
        if bad == "redirect":
            return httpx.Response(302, headers={"Location": "http://localhost"}, json={})
        if bad == "large":
            return httpx.Response(200, content=b"x" * 65537)
        if request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "mode": "deterministic"})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={"code": "invalid_request", "request_id": request_id,
                "message": "sensitive" if bad == "rejection" else
                           "Request does not satisfy the input contract."})
        result = {"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                  "evidence": "deterministic", "request_id": request_id}
        if bad == "schema":
            result["secret"] = "sensitive"
        if bad == "determinism":
            result["word_count"] = 5
        return httpx.Response(200, json=result)

    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(respond)))
    with pytest.raises(VerificationError) as error:
        deployment.https_checks("synthetic.azurecontainerapps.io", request_id)
    assert "sensitive" not in str(error.value)


def test_https_acceptance_operations_are_five_and_finite() -> None:
    """The accepted five logical HTTPS requests have distinct application-owned identities."""
    assert deployment.HTTPS_OPERATIONS == ("cloud-liveness", "cloud-readiness",
                                           "deterministic-inference-1",
                                           "deterministic-inference-2",
                                           "bounded-validation-rejection")
    assert len(set(deployment.HTTPS_OPERATIONS)) == 5
    assert deployment.REVIEWER_HTTPS_OPERATIONS == ("reviewer-health",)
    for label in deployment.HTTPS_OPERATIONS + deployment.REVIEWER_HTTPS_OPERATIONS:
        deployment._https_identity(label)
    for label in ("", "evil;rm", "cloud-liveness ", "hostile-token-bearing",
                  "deterministic-inference-0", "reviewer-health ", "reviewer-health2"):
        with pytest.raises(VerificationError, match="approved acceptance identity"):
            deployment._https_identity(label)


HOSTILE_CONTENT = ("Bearer ciphertext-token; path E:/hostile; dns evil.example; "
                   "subscription 12345678-90ab-cdef-1234-567890abcdef; rm -rf "
                   "\u202eencoded\r\nnewline;")


DAMAGE_CLASSES = {
    "connect": httpx.ConnectError, "connect-timeout": httpx.ConnectTimeout,
    "read": httpx.ReadError, "read-timeout": httpx.ReadTimeout,
    "write": httpx.WriteError, "write-timeout": httpx.WriteTimeout,
    "pool": httpx.PoolTimeout, "protocol": httpx.ProtocolError,
    "proxy": httpx.ProxyError, "wall-clock": TimeoutError,
    "unclassified": httpx.TooManyRedirects,
}


def https_respond(target: str, kind: str, request_id: str) -> httpx.Response:
    """Serve a deterministic positive flow with one damaged acceptance operation."""
    served = {"inference": 0}
    label_by_path = {"/health/live": "cloud-liveness", "/health/ready": "cloud-readiness"}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path in label_by_path:
            label = label_by_path[request.url.path]
        else:
            served["inference"] += 1
            label = ("bounded-validation-rejection" if json.loads(request.content)["text"] == ""
                     else f"deterministic-inference-{served['inference']}")
        if label != target:
            pass
        elif kind in DAMAGE_CLASSES and kind not in ("oversized", "schema-invalid"):
            raise DAMAGE_CLASSES[kind](HOSTILE_CONTENT)
        elif kind == "malformed-json":
            return httpx.Response(200, content=b'{"body-token": trailing,')
        elif kind == "schema-invalid":
            return httpx.Response(200, json={
                "word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                "evidence": "deterministic", "request_id": request_id,
                "extra": HOSTILE_CONTENT})
        elif kind == "oversized":
            return httpx.Response(200, content=("hostile" + HOSTILE_CONTENT).encode() * 2000)
        if request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "mode": "deterministic"})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={"code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})
    return respond


@pytest.mark.parametrize(("target", "kind", "label", "stage"), [
    ("cloud-liveness", "connect", "cloud-liveness", "at the transport stage (connect)"),
    ("cloud-readiness", "connect-timeout", "cloud-readiness",
     "at the transport stage (connect-timeout)"),
    ("deterministic-inference-1", "read", "deterministic-inference-1",
     "at the transport stage (read)"),
    ("deterministic-inference-2", "read-timeout", "deterministic-inference-2",
     "at the transport stage (read-timeout)"),
    ("bounded-validation-rejection", "write", "bounded-validation-rejection",
     "at the transport stage (write)"),
    ("cloud-readiness", "write-timeout", "cloud-readiness",
     "at the transport stage (write-timeout)"),
    ("cloud-liveness", "pool", "cloud-liveness", "at the transport stage (pool-timeout)"),
    ("cloud-liveness", "protocol", "cloud-liveness", "at the transport stage (protocol)"),
    ("cloud-liveness", "proxy", "cloud-liveness", "at the transport stage (proxy)"),
    ("cloud-liveness", "wall-clock", "cloud-liveness",
     "at the transport stage (wall-clock-timeout)"),
    ("cloud-liveness", "unclassified", "cloud-liveness",
     "at the transport stage (unclassified)"),
    ("deterministic-inference-1", "malformed-json", "deterministic-inference-1",
     "at receiving/JSON parsing"),
    ("deterministic-inference-1", "schema-invalid", "deterministic-inference-1",
     "schema validation"),
    ("cloud-liveness", "oversized", "cloud-liveness", None),
])

def test_https_failure_names_exactly_one_operation(target: str, kind: str, label: str,
                                                  stage: str | None,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Each damaged acceptance operation yields exactly its fixed finite identity text."""
    original = httpx.AsyncClient
    request_id = "b" * 32
    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(
                            https_respond(target, kind, request_id))))
    with pytest.raises(VerificationError) as error:
        deployment.https_checks("synthetic.azurecontainerapps.io", request_id)
    message = str(error.value)
    if stage:
        assert message == (f"HTTPS acceptance ({label}) failed {stage}; "
                           "no cloud success recorded.")
    else:
        assert message == f"HTTP response exceeded acceptance bound for ({label})."
    for leak in (HOSTILE_CONTENT, "Bearer", "hostile", "E:/hostile", "evil.example",
                 "12345678-90ab-cdef-1234-567890abcdef", "rm -rf", "\r\n", "\u202e",
                 "synthetic.azurecontainerapps.io", request_id, SUBSCRIPTION):
        assert leak not in message


def test_https_transport_subtype_classifier_is_finite_and_textfree() -> None:
    """Every proven transport class maps to exactly one finite token; text never reflects."""
    for cls, subtype in ((httpx.ConnectError, "connect"), (httpx.ConnectTimeout,
                         "connect-timeout"), (httpx.ReadError, "read"),
                         (httpx.ReadTimeout, "read-timeout"), (httpx.WriteError, "write"),
                         (httpx.WriteTimeout, "write-timeout"), (httpx.PoolTimeout,
                         "pool-timeout"), (httpx.ProtocolError, "protocol"),
                         (httpx.ProxyError, "proxy"), (httpx.UnsupportedProtocol, "protocol"),
                         (TimeoutError, "wall-clock-timeout")):
        hostile = cls(HOSTILE_CONTENT)
        assert deployment._https_transport_subtype(hostile) == subtype
    assert deployment._https_transport_subtype(httpx.TooManyRedirects(HOSTILE_CONTENT)) == \
        "unclassified"
    assert deployment._https_transport_subtype(httpx.DecodingError(HOSTILE_CONTENT)) == \
        "unclassified"

    class CompanionSubtype(httpx.TransportError):
        """A fabricated transport subclass outside the proven vocabulary."""

    assert deployment._https_transport_subtype(CompanionSubtype(HOSTILE_CONTENT)) == \
        "unclassified"
    assert deployment._https_transport_subtype(ValueError(HOSTILE_CONTENT)) == "unclassified"
    tokens = set()
    for token in (deployment._https_transport_subtype(cls(HOSTILE_CONTENT))
                  for cls in (httpx.HTTPError,) * 1):
        tokens.add(token)
    assert tokens == {"unclassified"}


def test_https_transport_subtype_vocabulary_is_finite() -> None:
    """The subtype vocabulary is five-supported-three-fallback finite and distinct."""
    assert deployment.HTTPS_TRANSPORT_SUBTYPES == ("connect", "connect-timeout", "read",
                                                  "read-timeout", "write", "write-timeout",
                                                  "pool-timeout", "protocol", "proxy",
                                                  "wall-clock-timeout", "unclassified")
    assert len(set(deployment.HTTPS_TRANSPORT_SUBTYPES)) == 11


def test_https_hostile_failure_stays_sanitized_through_cli(monkeypatch: pytest.MonkeyPatch,
                                                          tmp_path: Path,
                                                          capsys: pytest.CaptureFixture) -> None:
    """The CLI boundary prints only the fixed labelled diagnostic, never chained causes."""
    original = httpx.AsyncClient
    request_id = "b" * 32
    output = tmp_path / "no-acceptance.json"
    monkeypatch.setattr(deployment, "az_read", collector_double(observed(), []))
    monkeypatch.setattr(deployment.getpass, "getpass", lambda prompt: SUBSCRIPTION)
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)
    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(
                            https_respond("cloud-liveness", "connect", request_id))))
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--digest", DIGEST,
                        "--verify-cloud", "--reviewer-digest", REVIEWER_DIGEST,
                        "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1 and not output.exists()
    captured = capsys.readouterr()
    transcript = captured.out + captured.err
    assert ("HTTPS acceptance (cloud-liveness) failed at the transport stage (connect)"
            in transcript)
    for leak in (HOSTILE_CONTENT, "Bearer", "E:/hostile", "\r\n", "\u202e", SUBSCRIPTION,
                 "ConnectError", "verification should skip"):
        assert leak not in transcript


def test_render_is_offline_and_no_cloud_claim(monkeypatch: pytest.MonkeyPatch,
                                            tmp_path: Path) -> None:
    """Rendering has no Azure/Docker/HTTP calls and never emits deployed status."""
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)
    monkeypatch.setattr(deployment, "verify", lambda *args: pytest.fail("cloud reached"))
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", "reviewa",
                        "--reviewer-cidr", "8.8.8.8/32", "--render", "foundation",
                        "--output", str(tmp_path / "foundation.json")])
    deployment.main()
    assert json.loads((tmp_path / "foundation.json").read_text()) == arm_template(CONFIG)
    with pytest.raises(ValueError):
        deployment.destination(tmp_path / "foundation.json")
    with pytest.raises(ValueError):
        deployment.destination(ROOT / "evidence.json")


def candidate() -> dict:
    """Construct synthetic local validation data, never operator approval."""
    return {"classification": "LOCAL CI/CD CONTRACT", "source_clean": True,
            "deployment_authorized": False, "source_commit": "a" * 40,
            "image_id": "sha256:" + "b" * 64, "build": "passed",
            "container_acceptance": "passed", "gates": {"ruff": "passed", "pytest": "passed",
                "compileall": "passed",
                "security_contract": "passed/targeted-not-vulnerability-audit"}}


def manifest() -> bytes:
    """Return synthetic single-platform registry bytes bound to the fixture Docker content ID."""
    return json.dumps({"schemaVersion": 2,
                       "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
                       "config": {"digest": "sha256:" + "b" * 64},
                       "layers": [{"digest": "sha256:" + "c" * 64}]}).encode()


@pytest.mark.parametrize("key,value", [("source_clean", False), ("source_clean", 1),
                                      ("deployment_authorized", True), ("source_commit", "latest"),
                                      ("image_id", "latest"), ("build", "failed"),
                                      ("container_acceptance", "failed"), ("gates", {}),
                                      ("classification", "AZURE CLOUD")])
def test_publication_rejects_failed_or_forged_candidate(key: str, value: object) -> None:
    """No clean-source or quality-stage requirement can be bypassed by candidate JSON."""
    data = candidate()
    data[key] = value
    with pytest.raises(ValueError):
        publication(data, manifest())


@pytest.mark.parametrize("raw", [b"{", b"x" * 65537, b"{}", b'{"schemaVersion":1}',
                                b'{"schemaVersion":2,"mediaType":"index"}'],
                         ids=["malformed", "oversized", "empty", "schema", "index"])
def test_publication_rejects_bad_manifest(raw: bytes) -> None:
    """Malformed, oversized and multi-platform manifest identities cannot bind accepted content."""
    with pytest.raises(ValueError):
        publication(candidate(), raw)


def test_publication_binds_content_but_never_authorizes() -> None:
    """Registry manifest identity differs from Docker content ID and still grants no authority."""
    result = publication(candidate(), manifest())
    assert result["deployment_authorized"] is False
    assert result["registry_manifest_digest"] != result["image_id"]
    assert "OPERATOR REVIEW REQUIRED" in result["classification"]
    data = json.loads(manifest())
    data["config"]["digest"] = "sha256:" + "d" * 64
    with pytest.raises(ValueError):
        publication(candidate(), json.dumps(data).encode())


def test_https_success_is_five_bounded_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """The transport fixture exercises the happy path without live network or evidence output."""
    original = httpx.AsyncClient
    request_id = "b" * 32
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.scheme == "https" and request.headers["X-Request-ID"] == request_id
        if request.url.path.startswith("/health/"):
            return httpx.Response(200, json={"status": "alive" if
                request.url.path.endswith("live") else "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                        "evidence": "deterministic", "request_id": request_id})

    def client(**kwargs: object) -> httpx.AsyncClient:
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        assert kwargs["timeout"] == 60
        return original(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(deployment.httpx, "AsyncClient", client)
    deployment.https_checks("synthetic.azurecontainerapps.io", request_id)
    assert len(calls) == 5


def test_windows_cli_avoids_batch_shell(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """MSI command wrappers are resolved to direct Python execution instead of cmd.exe."""
    wrapper = tmp_path / "wbin" / "az.cmd"
    wrapper.parent.mkdir()
    wrapper.write_text("synthetic wrapper")
    runtime = tmp_path / "python.exe"
    runtime.write_text("synthetic runtime")
    monkeypatch.setattr(deployment.shutil, "which", lambda name: str(wrapper))

    def execute(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        assert command[:3] == [str(runtime), "-IBm", "azure.cli"]
        assert kwargs["env"]["AZURE_LOGGING_ENABLE_LOG_FILE"] == "false"
        return subprocess.CompletedProcess(command, 0, "{}", "")

    monkeypatch.setattr(deployment.subprocess, "run", execute)
    assert deployment.az_read(("group", "show"), subscription=SUBSCRIPTION,
                              label="group-observation") == {}
    runtime.unlink()
    with pytest.raises(VerificationError, match="batch execution forbidden"):
        deployment.az_read(("group", "show"), subscription=SUBSCRIPTION, label="group-observation")


def expected_registry() -> str:
    """Independently derive the approved registry ID exactly as the collector does."""
    return (f"/subscriptions/{SUBSCRIPTION}/resourceGroups/" + CONFIG.names["group"]
            + "/providers/Microsoft.ContainerRegistry/registries/" + CONFIG.names["registry"])


ARM_PINS = {
    "registry": ("Microsoft.ContainerRegistry/registries", "2023-07-01"),
    "workspace": ("Microsoft.OperationalInsights/workspaces", "2023-09-01"),
    "environment": ("Microsoft.App/managedEnvironments", "2025-01-01"),
    "app": ("Microsoft.App/containerApps", "2025-01-01"),
    "reviewer": ("Microsoft.App/containerApps", "2025-01-01"),
    "identity": ("Microsoft.ManagedIdentity/userAssignedIdentities", "2023-01-31"),
}


def expected_arm_uri(key: str) -> str:
    """Independently derive the approved pinned-version ARM URI for one unit."""
    kind, version = ARM_PINS[key]
    return (f"https://management.azure.com/subscriptions/{SUBSCRIPTION}/resourceGroups/"
            + CONFIG.names["group"] + f"/providers/{kind}/" + CONFIG.names[key]
            + f"?api-version={version}")


RESOURCE_LABELS = {key: key + "-resource" for key in ARM_PINS}
RESOURCE_URI_BY_LABEL = {key + "-resource": ("--method", "get", "--url", expected_arm_uri(key))
                         for key in ARM_PINS}
RESOURCE_IDENTITY_BY_LABEL = {key + "-resource": (key, CONFIG.names["group"], CONFIG.names[key])
                               for key in ARM_PINS}


def collector_double(state: dict, calls: list) -> object:
    """Adapt synthetic observations to real collector commands without calling Azure."""
    def read(command: tuple[str, ...], *args: str, label: str, subscription: str,
             phase: str = "",
             arm_resource: tuple[str, str, str] | None = None) -> object:
        calls.append((command, args, subscription))
        assert label in deployment.READ_LABELS
        assert phase in ("initial-collection", "monitor-receipt", "final-drift-check")
        assert subscription == SUBSCRIPTION
        assert not ("--scope" in args and "--all" in args)
        if command == ("group", "show"):
            assert label == "group-observation"
            return copy.deepcopy(state["group"])
        if command == ("resource", "list"):
            assert label == "resource-inventory"
            return copy.deepcopy(state["inventory"])
        if command == ("rest",):
            assert args[0] == "--method" and args[1] == "get" and args[2] == "--url"
            assert arm_resource is not None
            key, group, name = arm_resource
            assert group == CONFIG.names["group"] and name == CONFIG.names[key]
            key = next(k for k in ARM_PINS if args[3] == expected_arm_uri(k))
            assert label == RESOURCE_LABELS[key]
            return copy.deepcopy(state[key])
        if command == ("role", "assignment", "list"):
            assert "--assignee-object-id" in args and "--include-groups" in args
            assert args[args.index("--assignee-object-id") + 1] == PRINCIPAL
            assert "--resource-group" not in args and "" not in args
            if "--all" in args:
                assert label == "role-assignments-all" and "--scope" not in args
                return copy.deepcopy(state["roles"])
            assert args[args.index("--scope") + 1] == expected_registry()
            assert "--include-inherited" in args and label == "role-assignments-inherited"
            return copy.deepcopy(state["inherited_roles"])
        if command == ("containerapp", "revision", "list"):
            name = args[args.index("--name") + 1]
            if name == CONFIG.names["app"]:
                assert label == "containerapp-revisions"
                return copy.deepcopy(state["revisions"])
            assert name == CONFIG.names["reviewer"] and label == "containerapp-reviewer-revisions"
            return copy.deepcopy(state["reviewer_revisions"])
        if command == ("acr", "manifest", "show-metadata"):
            assert label == "acr-manifest-metadata"
            repository = args[args.index("--name") + 1]
            if repository == "module10-ai@" + DIGEST:
                return copy.deepcopy(state["manifest"])
            assert repository == "module10-ai-reviewer@" + REVIEWER_DIGEST
            return copy.deepcopy(state["reviewer_manifest"])
        if command == ("acr", "config", "authentication-as-arm", "show"):
            assert label == "acr-arm-auth"
            return copy.deepcopy(state["arm_auth"])
        if command == ("monitor", "log-analytics", "query"):
            assert label == "monitor-log-analytics" and phase == "monitor-receipt"
            return [{"successes": 2, "failures": 1}]
        pytest.fail("Unexpected collector command")
    return read


def test_real_collector_and_verifier_bind_every_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both snapshots, RBAC views and monitor query use the independent subscription."""
    calls = []
    monkeypatch.setattr(deployment, "az_read", collector_double(observed(), calls))
    monkeypatch.setattr(deployment, "https_checks", lambda *args: None)
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: None)
    evidence = deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    assert evidence["classification"] == "AZURE CLOUD / DETERMINISTIC INFERENCE"
    assert SUBSCRIPTION not in json.dumps(evidence) and PRINCIPAL not in json.dumps(evidence)
    roles = [args for command, args, _ in calls if command == ("role", "assignment", "list")]
    assert len(roles) == 4
    assert sum("--all" in args for args in roles) == 2
    assert sum("--scope" in args and "--include-inherited" in args for args in roles) == 2
    assert len(calls) == 31  # Two fifteen-read snapshots and one telemetry query.


def test_rest_transport_builds_pinned_uris_for_all_units(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Every resource read is one az rest GET bound to its exact pinned ARM URI.

    The five kinds and both application units (app and reviewer) each use the
    pinned api-version and the independently validated subscription; no generic
    resource-show argv survives the correction.
    """
    calls = []
    monkeypatch.setattr(deployment, "az_read", collector_double(observed(), calls))
    deployment.collect(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    rests = [entry for entry in calls if entry[0] == ("rest",)]
    assert len(rests) == 6
    assert {args[3] for _, args, _ in rests} == {expected_arm_uri(k) for k in ARM_PINS}
    for _, args, subscription in rests:
        assert subscription == SUBSCRIPTION
        assert args[0] == "--method" and args[1] == "get" and args[2] == "--url"
        assert "--resource-type" not in args and "--api-version" not in args
    for key in ARM_PINS:
        assert any(args[3] == expected_arm_uri(key) for _, args, _ in rests)
    assert not any(command == ("resource", "show") for command, _, _ in calls)


def test_rest_read_is_restricted_to_one_pinned_management_get(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The az rest boundary rejects methods, hosts, scopes and subscriptions off the pin."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    argv = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        argv.append(command)
        assert command[command.index("--subscription") + 1] == SUBSCRIPTION
        assert command[command.index("--url") + 1] == expected_arm_uri("registry")
        return subprocess.CompletedProcess(command, 0, '{"id": "nested"}', "")

    monkeypatch.setattr(deployment.subprocess, "run", run)
    assert deployment.az_read(("rest",), "--method", "get", "--url",
                              expected_arm_uri("registry"), subscription=SUBSCRIPTION,
                              label="registry-resource",
                              arm_resource=RESOURCE_IDENTITY_BY_LABEL["registry-resource"]
                              ) == {"id": "nested"}
    other = str(uuid5(NAMESPACE_URL, "module10.synthetic.other-subscription"))
    for bad in (
        ("--method", "post", "--url", expected_arm_uri("registry")),
        ("--method", "get", "--url", "https://evil.example/subscriptions/" + SUBSCRIPTION
         + "/resourceGroups/" + CONFIG.names["group"] + "/providers/"
         + ARM_PINS["app"][0] + "/" + CONFIG.names["app"] + "?api-version=2025-01-01"),
        ("--method", "get", "--url", expected_arm_uri("registry").replace(SUBSCRIPTION, other)),
        ("--method", "get", "--url",
         expected_arm_uri("registry").replace(f"?api-version={ARM_PINS['registry'][1]}", "")),
        ("--method", "get", "--url", expected_arm_uri("registry"), "--body", "{}"),
        ("--url", expected_arm_uri("registry")),
    ):
        with pytest.raises(VerificationError, match="pinned ARM management GETs"):
            deployment.az_read(("rest",), *bad, subscription=SUBSCRIPTION,
                               label="registry-resource",
                               arm_resource=RESOURCE_IDENTITY_BY_LABEL["registry-resource"])
    assert len(argv) == 1


def test_rest_read_rejects_unapproved_resource_identities(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The rest boundary admits only the pinned identity, version and URI.

    The Coordinator's finding is that a subscription-prefix check and the
    presence of the substring "api-version=" do not by themselves enforce an
    approved API version, resource group, provider/type or resource name. Each
    variant below must therefore fail closed.
    """
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    monkeypatch.setattr(deployment.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(
                            command, 0, "{}", ""))
    identity = RESOURCE_IDENTITY_BY_LABEL["registry-resource"]
    base = expected_arm_uri("registry")
    for bad_url in (
        base.replace("api-version=2023-07-01", "api-version=2099-01-01"),
        base.replace("api-version=2023-07-01", "api-version=2023-07-01&api-version=1"),
        base.replace("api-version=2023-07-01", "api-version=2023-07-01&$expand=instances"),
        base.replace("api-version=2023-07-01", "api-version=2023-07-01#fragment"),
        base.replace("resourceGroups/" + CONFIG.names["group"],
                     "resourceGroups/rg-module10-someothergroup"),
        base.replace("/providers/" + ARM_PINS["registry"][0],
                     "/providers/Microsoft.Authorization/roleAssignments"),
        base.replace("/" + CONFIG.names["registry"], "/m10acr-othername"),
        base.replace("management.azure.com", "management.azure.com.evil.example"),
    ):
        with pytest.raises(VerificationError, match="pinned ARM management GETs"):
            deployment.az_read(("rest",), "--method", "get", "--url", bad_url,
                               subscription=SUBSCRIPTION, label="registry-resource",
                               arm_resource=identity)
    with pytest.raises(VerificationError, match="approved resource identity"):
        deployment.az_read(("rest",), "--method", "get", "--url", base,
                           subscription=SUBSCRIPTION, label="registry-resource")
    with pytest.raises(VerificationError, match="approved resource identity"):
        deployment.az_read(("rest",), "--method", "get", "--url", base,
                           subscription=SUBSCRIPTION, label="registry-resource",
                           arm_resource=("unlisted", CONFIG.names["group"],
                                          CONFIG.names["registry"]))
    with pytest.raises(VerificationError, match="does not match its approved resource"):
        deployment.az_read(("rest",), "--method", "get", "--url", base,
                           subscription=SUBSCRIPTION, label="app-resource",
                           arm_resource=identity)


@pytest.mark.parametrize("view", ["roles", "inherited_roles"])
@pytest.mark.parametrize("scope", ["subscription", "group", "sibling", "other-group", "parent"])
def test_collector_rejects_authority_outside_registry(view: str, scope: str,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Full subscription and ancestor lists expose forbidden assignments before HTTP."""
    state = observed()
    extra = copy.deepcopy(state[view][0])
    root = f"/subscriptions/{SUBSCRIPTION}"
    scopes = {"subscription": root, "group": root + "/resourceGroups/" + CONFIG.names["group"],
              "sibling": state["workspace"]["id"],
              "other-group": root + "/resourceGroups/synthetic-other",
              "parent": "/providers/Microsoft.Management/managementGroups/synthetic-parent"}
    extra["scope"] = scopes[scope]
    state[view].append(extra)
    monkeypatch.setattr(deployment, "az_read", collector_double(state, []))
    monkeypatch.setattr(deployment, "https_checks", lambda *a: pytest.fail("HTTP reached"))
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: pytest.fail("HTTP reached"))
    with pytest.raises(VerificationError):
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)


@pytest.mark.parametrize("view", ["roles", "inherited_roles"])
@pytest.mark.parametrize("bad", [None, [], {}, {"value": [], "nextLink": "untrusted"},
                                 [None], [True], ["partial"]])
def test_rbac_partial_or_malformed_lists_fail(view: str, bad: object) -> None:
    """Missing pages, envelopes, wrong types and absent expected assignments cannot pass."""
    state = observed()
    state[view] = bad
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("view", ["roles", "inherited_roles"])
@pytest.mark.parametrize("field", ["id", "scope", "principalId", "principalType",
                                  "roleDefinitionId"])
def test_rbac_missing_required_fields_fail(view: str, field: str) -> None:
    """Successful CLI status cannot substitute for a complete assignment identity."""
    state = observed()
    del state[view][0][field]
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


def test_missing_inherited_collection_fails() -> None:
    """A subscription-only result cannot stand in for the required inherited read."""
    state = observed()
    del state["inherited_roles"]
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("change", ["push", "owner", "group", "assignment", "definition"])
def test_rbac_exact_identity_and_authority(change: str) -> None:
    """Broader roles, group authority, conflicting observations and forged role paths fail."""
    state = observed()
    role = state["inherited_roles"][0]
    if change in ("push", "owner"):
        role["roleDefinitionId"] = "/synthetic/" + change
    elif change == "group":
        role["principalType"] = "Group"
    elif change == "assignment":
        role["id"] = role["id"].rsplit("/", 1)[0] + "/" + str(uuid5(NAMESPACE_URL, "other"))
    else:
        role["roleDefinitionId"] = "/untrusted/" + ACR_PULL
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("bad", [None, "", True, 42, "not-an-id", "0" * 32])
def test_null_or_malformed_principals_fail(bad: object,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Matching malformed identifiers cannot grant acceptance or reach a role query."""
    state = observed()
    state["identity"]["properties"]["principalId"] = bad
    state["roles"][0]["principalId"] = bad
    state["inherited_roles"][0]["principalId"] = bad
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    calls = []
    monkeypatch.setattr(deployment, "az_read", collector_double(state, calls))
    with pytest.raises(VerificationError):
        deployment.collect(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    assert not any(command == ("role", "assignment", "list") for command, _, _ in calls)


@pytest.mark.parametrize("target", ["app", "revision", "both"])
@pytest.mark.parametrize("probe_index", [0, 1, 2])
@pytest.mark.parametrize("field,value", [
    ("host", "external.example"),
    ("httpHeaders", [{"name": "Authorization", "value": "synthetic-sensitive"}]),
    ("httpHeaders", [{"name": "X-Custom", "value": "synthetic"}]),
    ("unknown", "unapproved"),
])
def test_probe_extra_fields_fail_closed(target: str, probe_index: int,
                                        field: str, value: object) -> None:
    """Review exploits fail even when app and active revision agree on the extra fields."""
    state = observed()
    templates = []
    if target in ("app", "both"):
        templates.append(state["app"]["properties"]["template"])
    if target in ("revision", "both"):
        templates.append(state["revisions"][0]["properties"]["template"])
    for template in templates:
        template["containers"][0]["probes"][probe_index]["httpGet"][field] = value
    with pytest.raises(VerificationError) as error:
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert "synthetic-sensitive" not in str(error.value)


def test_consistently_wrong_subscription_fails() -> None:
    """An internally coherent deployment in another subscription is still rejected."""
    state = observed()
    other = str(uuid5(NAMESPACE_URL, "module10.synthetic.other-subscription"))
    state = json.loads(json.dumps(state).replace(SUBSCRIPTION, other))
    with pytest.raises(VerificationError, match="expected subscription") as error:
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert SUBSCRIPTION not in str(error.value) and other not in str(error.value)


@pytest.mark.parametrize("bad", [None, "", True, "default", "0" * 32])
def test_invalid_subscription_never_reaches_cli(bad: object,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing independent binding cannot fall back to the CLI account default."""
    monkeypatch.setattr(deployment.shutil, "which", lambda *a: pytest.fail("CLI reached"))
    with pytest.raises(VerificationError):
        deployment.az_read(("group", "show"), subscription=bad, label="group-observation")


@pytest.mark.parametrize("args", [("--scope", "synthetic", "--all"),
                                  ("--subscription", "default"), ("-s", "default")])
def test_cli_forbids_invalid_scope_and_subscription_override(
        args: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject invalid role flags and subscription substitution before process execution."""
    monkeypatch.setattr(deployment.shutil, "which", lambda *a: pytest.fail("CLI reached"))
    with pytest.raises(VerificationError):
        deployment.az_read(("role", "assignment", "list"), *args, subscription=SUBSCRIPTION,
                            label="role-assignments-all")


def test_rbac_reads_omit_resource_group_and_keep_required_bindings(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Both RBAC reads omit --resource-group while keeping their required bindings.

    azure-cli rejects an empty group value as a usage error, and a non-empty
    group conflicts with the --all read and is redundant with --scope. The
    verifier therefore omits the flag entirely and keeps the least-authority
    read shape: subscription binding, principal and --include-groups on both
    reads, --all without a scope on the wide read, and the registry scope with
    --include-inherited on the narrow read.
    """
    calls = []
    monkeypatch.setattr(deployment, "az_read", collector_double(observed(), calls))
    deployment.collect(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)
    reads = [args for command, args, _ in calls
             if command == ("role", "assignment", "list")]
    assert len(reads) == 2
    for args in reads:
        assert "--resource-group" not in args
        assert "" not in args
        assert not ("--all" in args and "--scope" in args)
        assert args[args.index("--assignee-object-id") + 1] == PRINCIPAL
        assert "--include-groups" in args
    wide = next(args for args in reads if "--all" in args)
    narrow = next(args for args in reads if "--scope" in args)
    assert "--scope" not in wide
    assert narrow[narrow.index("--scope") + 1] == expected_registry()
    assert "--include-inherited" in narrow and "--all" not in narrow


def test_cli_explicit_subscription_ignores_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """The process command binds reads without relying on mutable account defaults."""
    monkeypatch.setattr(deployment.shutil, "which", lambda *a: "az")
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", "synthetic-other-default")

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        assert command[command.index("--subscription") + 1] == SUBSCRIPTION
        return subprocess.CompletedProcess(command, 0, "{}", "")

    monkeypatch.setattr(deployment.subprocess, "run", run)
    assert deployment.az_read(("group", "show"), subscription=SUBSCRIPTION,
                              label="group-observation") == {}


RBAC_WIDE_ARGS = ("--assignee-object-id", PRINCIPAL, "--include-groups",
                  "--fill-principal-name", "false",
                  "--fill-role-definition-name", "false", "--all")
RBAC_NARROW_ARGS = ("--assignee-object-id", PRINCIPAL, "--include-groups",
                    "--fill-principal-name", "false",
                    "--fill-role-definition-name", "false",
                    "--scope", expected_registry(), "--include-inherited")


def rbac_child_reads(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """Run both RBAC types through the real az_read boundary and record child state."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    environments = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        environments.append(dict(kwargs["env"]))
        assert "--resource-group" not in command and "" not in command
        assert command[command.index("--subscription") + 1] == SUBSCRIPTION
        assert "--assignee-object-id" in command and "--include-groups" in command
        assert command[command.index("--fill-principal-name") + 1] == "false"
        assert command[command.index("--fill-role-definition-name") + 1] == "false"
        if "--all" in command:
            assert "--scope" not in command and "--include-inherited" not in command
        else:
            assert command[command.index("--scope") + 1] == expected_registry()
            assert "--include-inherited" in command and "--all" not in command
        return subprocess.CompletedProcess(command, 0, "{}", "")

    monkeypatch.setattr(deployment.subprocess, "run", run)
    assert deployment.az_read(("role", "assignment", "list"), *RBAC_WIDE_ARGS,
                              subscription=SUBSCRIPTION,
                              label="role-assignments-all") == {}
    assert deployment.az_read(("role", "assignment", "list"), *RBAC_NARROW_ARGS,
                              subscription=SUBSCRIPTION,
                              label="role-assignments-inherited") == {}
    assert len(environments) == 2
    return environments


def test_rbac_reads_survive_injected_defaults_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """An operator defaults.group cannot reach either RBAC read through the child CLI."""
    monkeypatch.setenv("AZURE_DEFAULTS_GROUP", "synthetic-default-group")
    monkeypatch.setattr(deployment.getpass, "getuser", lambda: "reviewer")
    environments = rbac_child_reads(monkeypatch)
    for environment in environments:
        assert environment["AZURE_DEFAULTS_GROUP"] == ""
        assert environment["AZURE_LOCAL_CONTEXT_REVIEWER"] == "off"
    assert os.environ["AZURE_DEFAULTS_GROUP"] == "synthetic-default-group"
    assert os.environ.get("AZURE_LOCAL_CONTEXT_REVIEWER") is None


def test_rbac_reads_survive_injected_persisted_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """An operator persisted resource_group_name cannot alter either RBAC read.

    Local context, not argv, is the persistence injection channel: this models
    its enabled operator-side state through the same username-scoped variable
    the CLI reads, and requires the child override to be exactly off.
    """
    monkeypatch.setattr(deployment.getpass, "getuser", lambda: "reviewer")
    monkeypatch.setenv("AZURE_LOCAL_CONTEXT_REVIEWER", "on")
    monkeypatch.setenv("AZURE_DEFAULTS_GROUP", "synthetic-persisted-group")
    environments = rbac_child_reads(monkeypatch)
    for environment in environments:
        assert environment["AZURE_LOCAL_CONTEXT_REVIEWER"] == "off"
        assert environment["AZURE_DEFAULTS_GROUP"] == ""
    assert os.environ["AZURE_LOCAL_CONTEXT_REVIEWER"] == "on"
    assert os.environ["AZURE_DEFAULTS_GROUP"] == "synthetic-persisted-group"


def test_rbac_child_local_context_fails_safe_without_username(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed username lookup fabricates no local-context authority and reads stay valid."""
    for key in (key for key in os.environ if key.startswith("AZURE_LOCAL_CONTEXT_")):
        monkeypatch.delenv(key)

    def unavailable() -> str:
        raise OSError("No user name could be determined.")

    monkeypatch.setattr(deployment.getpass, "getuser", unavailable)
    environments = rbac_child_reads(monkeypatch)
    for environment in environments:
        assert environment["AZURE_DEFAULTS_GROUP"] == ""
        assert not [key for key in environment if key.startswith("AZURE_LOCAL_CONTEXT_")]
    assert not [key for key in os.environ if key.startswith("AZURE_LOCAL_CONTEXT_")]


@pytest.mark.parametrize("stderr", [
    "group or scope are not required when --all is used",
    'Resource group "synthetic-foreign-group" is redundant because scope is supplied',
    "usage error: --resource-group can't be an empty string",
], ids=["all-conflict", "redundant", "empty-group"])
def test_residual_group_state_failure_is_sanitized(stderr: str,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Known operator-local CLI-state contract failures get one sanitized actionable error."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    monkeypatch.setattr(deployment.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(
                            command, 2, "", stderr))
    with pytest.raises(VerificationError) as error:
        deployment.az_read(("role", "assignment", "list"), *RBAC_WIDE_ARGS,
                           subscription=SUBSCRIPTION, label="role-assignments-all")
    message = str(error.value)
    assert "resource-group defaults or parameter persistence" in message
    assert "No acceptance evidence" in message
    for leak in (SUBSCRIPTION, PRINCIPAL, "synthetic-foreign-group", "unrequired",
                 "usage error", "can't be an empty string", "is redundant because",
                 "not required when"):
        assert leak not in message


def test_unrelated_cli_failure_stays_generic(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the fixed local-state contract messages get the classification treatment."""
    monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
    monkeypatch.setattr(deployment.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 3, "",
                                                    "unrelated sensitive diagnostic"))
    with pytest.raises(VerificationError, match=r"\(group-observation\) failed; inspect access") \
            as error:
        deployment.az_read(("group", "show"), subscription=SUBSCRIPTION, label="group-observation")
    assert "sensitive" not in str(error.value)


@pytest.mark.parametrize("stderr", [
    "group or scope are not required when --all is used",
    'Resource group "synthetic-foreign-group" is redundant because scope is supplied',
    "usage error: --resource-group can't be an empty string",
], ids=["all-conflict", "redundant", "empty-group"])
def test_residual_group_state_failure_records_no_evidence(stderr: str,
                                                         monkeypatch: pytest.MonkeyPatch,
                                                         tmp_path: Path,
                                                         capsys: pytest.CaptureFixture) -> None:
    """Residual default-state interference through main leaves no artifact and echoes nothing."""
    double = collector_double(observed(), [])
    output = tmp_path / "no-acceptance.json"
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)
    monkeypatch.setattr(deployment.getpass, "getpass", lambda prompt: SUBSCRIPTION)
    monkeypatch.setattr(deployment, "https_checks", lambda *a: pytest.fail("HTTP reached"))
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: pytest.fail("HTTP reached"))

    real_az_read = deployment.az_read

    def az_read(command: tuple[str, ...], *args: str, label: str, subscription: str,
                phase: str = "",
                arm_resource: tuple[str, str, str] | None = None) -> object:
        if command == ("role", "assignment", "list"):
            monkeypatch.setattr(deployment.shutil, "which", lambda name: "az")
            monkeypatch.setattr(deployment.subprocess, "run", lambda cmd, **kw:
                                subprocess.CompletedProcess(cmd, 2, "", stderr))
            return real_az_read(command, *args, subscription=subscription, label=label,
                                phase=phase, arm_resource=arm_resource)
        return double(command, *args, label=label, subscription=subscription, phase=phase,
                       arm_resource=arm_resource)

    monkeypatch.setattr(deployment, "az_read", az_read)
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--digest", DIGEST,
                        "--verify-cloud", "--reviewer-digest", REVIEWER_DIGEST,
                        "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1 and not output.exists()
    captured = capsys.readouterr()
    transcript = captured.out + captured.err
    assert "resource-group defaults or parameter persistence" in transcript
    assert "No acceptance evidence" in transcript
    for leak in (SUBSCRIPTION, PRINCIPAL, "synthetic-foreign-group", "usage error",
                 "can't be an empty string", "is redundant because", "not required when"):
        assert leak not in transcript


@pytest.mark.parametrize("view", ["roles", "inherited_roles"])
def test_failed_rbac_read_prevents_evidence(view: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Either failed authority read prevents HTTP and success evidence construction."""
    read = collector_double(observed(), [])

    def failing(command: tuple[str, ...], *args: str, label: str, subscription: str,
                phase: str = "",
                arm_resource: tuple[str, str, str] | None = None) -> object:
        if command == ("role", "assignment", "list") and (
                (view == "roles" and "--all" in args)
                or (view == "inherited_roles" and "--scope" in args)):
            raise VerificationError("Synthetic RBAC collection failure.")
        return read(command, *args, label=label, subscription=subscription, phase=phase,
                      arm_resource=arm_resource)

    monkeypatch.setattr(deployment, "az_read", failing)
    monkeypatch.setattr(deployment, "https_checks", lambda *a: pytest.fail("HTTP reached"))
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: pytest.fail("HTTP reached"))
    with pytest.raises(VerificationError):
        deployment.verify(CONFIG, DIGEST, SUBSCRIPTION, reviewer_digest=REVIEWER_DIGEST)


def test_acr_uses_documented_default_and_retains_receipt_gate() -> None:
    """No unsupported ARM authentication policy is emitted; its required state is verified."""
    registry = arm_template(CONFIG)["resources"][0]
    assert "azureADAuthenticationAsArmPolicy" not in json.dumps(registry)
    state = observed()
    state["arm_auth"] = {"status": "disabled"}
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


def test_private_subscription_refuses_echo_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """A noninteractive environment cannot silently echo the expected subscription."""
    def fallback(prompt: str) -> str:
        raise deployment.getpass.GetPassWarning("synthetic fallback")

    monkeypatch.setattr(deployment.getpass, "getpass", fallback)
    with pytest.raises(VerificationError, match="private interactive"):
        deployment.private_subscription()


@pytest.mark.parametrize("failure", ["roles", "inherited_roles", "subscription", "probe"])
def test_cli_acceptance_never_writes_failed_evidence(failure: str,
                                                   monkeypatch: pytest.MonkeyPatch,
                                                   tmp_path: Path,
                                                   capsys: pytest.CaptureFixture) -> None:
    """Exploit and partial-response regressions fail through the real command entry point."""
    state = observed()
    if failure in ("roles", "inherited_roles"):
        state[failure] = {"value": state[failure], "nextLink": "synthetic-partial"}
    elif failure == "subscription":
        other = str(uuid5(NAMESPACE_URL, "module10.synthetic.wrong-entrypoint-subscription"))
        state = json.loads(json.dumps(state).replace(SUBSCRIPTION, other))
    else:
        state["app"]["properties"]["template"]["containers"][0]["probes"][0]["httpGet"][
            "host"] = "external.example"
    output = tmp_path / "no-acceptance.json"
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)
    monkeypatch.setattr(deployment, "az_read", collector_double(state, []))
    monkeypatch.setattr(deployment.getpass, "getpass", lambda prompt: SUBSCRIPTION)
    monkeypatch.setattr(deployment, "https_checks", lambda *a: pytest.fail("HTTP reached"))
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: pytest.fail("HTTP reached"))
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--digest", DIGEST,
                        "--verify-cloud", "--reviewer-digest", REVIEWER_DIGEST,
                        "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1 and not output.exists()
    captured = capsys.readouterr()
    assert "Cloud verification passed" not in captured.out
    assert SUBSCRIPTION not in captured.out + captured.err


def synthetic_pipe(payload: bytes) -> io.TextIOWrapper:
    """Production-shaped redirected stdin: binary buffer behind a text wrapper."""
    return io.TextIOWrapper(io.BytesIO(payload), encoding="ascii")


@pytest.mark.parametrize("payload", ["valid", "lf", "crlf", "missing", "empty", "bad",
                                     "zero", "compact", "braces", "extra", "oversize"])
def test_private_pipe_entrypoint(payload: str, monkeypatch: pytest.MonkeyPatch,
                                tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """Exercise actual input, collector and evidence path without cloud operations."""
    values = {"valid": SUBSCRIPTION, "lf": SUBSCRIPTION + "\n",
              "crlf": SUBSCRIPTION + "\r\n", "missing": "", "empty": "\n",
              "bad": "synthetic-malformed-private", "zero": str(UUID(int=0)),
              "compact": SUBSCRIPTION.replace("-", ""), "braces": "{" + SUBSCRIPTION + "}",
              "extra": SUBSCRIPTION + "\nX", "oversize": SUBSCRIPTION + "x" * 100}
    value = values[payload]
    calls = []
    output = tmp_path / "acceptance.json"
    monkeypatch.setattr(sys, "stdin", synthetic_pipe(value.encode("ascii")))
    monkeypatch.setattr(deployment.getpass, "getpass", lambda *a: pytest.fail("fallback"))
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)
    monkeypatch.setattr(deployment, "az_read", collector_double(observed(), calls))
    monkeypatch.setattr(deployment, "https_checks", lambda *a: None)
    monkeypatch.setattr(deployment, "reviewer_health_check", lambda *a: None)
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--digest", DIGEST,
                        "--verify-cloud", "--reviewer-digest", REVIEWER_DIGEST,
                        "--subscription-stdin", "--output", str(output)])
    if payload in {"valid", "lf", "crlf"}:
        deployment.main()
        assert calls and SUBSCRIPTION not in output.read_text()
    else:
        with pytest.raises(SystemExit) as error:
            deployment.main()
        assert error.value.code == 1
        assert not calls and not output.exists()
    captured = capsys.readouterr()
    assert SUBSCRIPTION not in captured.out + captured.err
    if value.strip():
        assert value.strip() not in captured.out + captured.err


def test_prevalidation_failure_attribution(monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path,
                                           capsys: pytest.CaptureFixture) -> None:
    """Operator input/config failures one-shot the fixed pre-verification stage text."""
    output = tmp_path / "no-acceptance.json"
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", "evil;rm",
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--render", "foundation",
                        "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1 and not output.exists()
    captured = capsys.readouterr()
    transcript = captured.out + captured.err
    assert "Pre-verification input/configuration validation failed" in transcript
    assert "No cloud acceptance was recorded" in transcript
    for leak in ("evil;rm", "tmp_path", "output"):
        assert leak not in transcript


def test_prevalidation_keeps_expected_verifier_message(monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture) -> None:
    """A require-raised VerificationError keeps its own text, not the stage collapse."""
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--render", "foundation",
                        "--output", "unused.json", "--subscription-stdin"])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    captured = capsys.readouterr()
    transcript = captured.out + captured.err
    assert error.value.code == 1
    assert "Private subscription stdin is only valid with --verify-cloud." in transcript
    assert "Pre-verification input/configuration validation failed" not in transcript


def test_unexpected_internal_failure_cannot_echo_exception_text(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        capsys: pytest.CaptureFixture) -> None:
    """Arbitrary ValueError text from an unclassified stage stays out of CLI output."""
    output = tmp_path / "no-acceptance.json"
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)

    def leaking(config: object, *args: object) -> object:
        raise ValueError("synthetic secret path E:/tmp/x; rm -rf")

    monkeypatch.setattr(deployment, "arm_template", leaking)
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--render", "foundation",
                        "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1 and not output.exists()
    captured = capsys.readouterr()
    transcript = captured.out + captured.err
    assert "Module 10 deployment command failed; check inputs/access/state" in transcript
    assert "No cloud acceptance was recorded" in transcript
    for leak in ("synthetic secret", "rm -rf", "E:/tmp", str(tmp_path), str(output)):
        assert leak not in transcript


@pytest.mark.parametrize("error", [
    PermissionError(13, "synthetic os secret E:/tmp/x"),
    FileExistsError(17, "synthetic os secret E:/tmp/x"),
])
def test_persistence_failure_reports_no_acceptance(error: Exception,
                                                  monkeypatch: pytest.MonkeyPatch,
                                                  tmp_path: Path,
                                                  capsys: pytest.CaptureFixture) -> None:
    """A persistence failure at the success boundary is sanitized and yields no evidence."""
    output = tmp_path / "blocked.json"
    monkeypatch.setattr(deployment, "evidence_root", lambda: tmp_path)

    def broken_open(self: Path, *args: object, **kwargs: object) -> object:
        raise error

    monkeypatch.setattr(deployment.Path, "open", broken_open)
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--render", "app",
                        "--digest", DIGEST, "--reviewer-digest", REVIEWER_DIGEST,
                        "--output", str(output)])
    with pytest.raises(SystemExit) as exit_error:
        deployment.main()
    assert exit_error.value.code == 1 and not output.exists()
    captured = capsys.readouterr()
    transcript = captured.out + captured.err
    assert "Success evidence could not be persisted" in transcript
    assert "no cloud acceptance was recorded" in transcript
    assert "Cloud verification passed." not in transcript
    assert "Offline ARM contract rendered" not in transcript
    for leak in ("synthetic os secret", "E:/tmp", str(tmp_path), str(output)):
        assert leak not in transcript


def test_private_pipe_rejects_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Explicit pipe mode cannot silently become an echoing terminal read."""
    stream = synthetic_pipe(SUBSCRIPTION.encode("ascii"))
    monkeypatch.setattr(stream, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdin", stream)
    with pytest.raises(VerificationError, match="redirected operator pipe"):
        deployment.private_subscription(from_stdin=True)


@pytest.mark.parametrize(("name", "payload", "accepted"), [
    ("no-terminal", SUBSCRIPTION, True),
    ("lf", SUBSCRIPTION + "\n", True),
    ("crlf", SUBSCRIPTION + "\r\n", True),
    ("leading-space", " " + SUBSCRIPTION, False),
    ("trailing-space", SUBSCRIPTION + " ", False),
    ("trailing-tab", SUBSCRIPTION + "\t", False),
    ("lf-lf", SUBSCRIPTION + "\n\n", False),
    ("crlf-crlf", SUBSCRIPTION + "\r\n\r\n", False),
    ("cr-only", SUBSCRIPTION + "\r", False),
    ("embedded-lf", SUBSCRIPTION[:18] + "\n" + SUBSCRIPTION[18:], False),
    ("extra-data", SUBSCRIPTION + "\nX", False),
    ("zero-uuid", str(UUID(int=0)), False),
    ("malformed", "synthetic-malformed-private", False),
    ("empty", "", False),
    ("truncated", SUBSCRIPTION[:35], False),
])
def test_private_pipe_transport_accepts_only_bounded_terminator(
        name: str, payload: str, accepted: bool,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The raw stdin boundary accepts a canonical UUID plus at most one LF/CRLF.

    Text-mode newline translation is bypassed (the pipe supplies raw bytes), so
    the decision cannot flip on a lone CR, a chunk-split CRLF or wrapper mode.
    """
    monkeypatch.setattr(sys, "stdin", synthetic_pipe(payload.encode("ascii")))
    if accepted:
        assert deployment.private_subscription(from_stdin=True) == SUBSCRIPTION
        return
    with pytest.raises(VerificationError) as error:
        deployment.private_subscription(from_stdin=True)
    assert SUBSCRIPTION not in str(error.value)


@pytest.mark.parametrize("value", [None, "", " " + SUBSCRIPTION, SUBSCRIPTION + " ",
                                   SUBSCRIPTION + "\t", SUBSCRIPTION + "\n",
                                   "{" + SUBSCRIPTION + "}", SUBSCRIPTION.replace("-", ""),
                                   str(UUID(int=0)), "synthetic-malformed", 12345])
def test_identifier_remains_strict(value: object) -> None:
    """The strict identifier gate is unchanged and rejects every noncanonical form."""
    with pytest.raises(VerificationError, match="Require a canonical nonzero UUID"):
        deployment.identifier(value)


def test_interactive_channel_ignores_redirected_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the switch only the private prompt supplies independent authority."""
    monkeypatch.setattr(sys, "stdin", io.StringIO("untrusted observed state"))
    monkeypatch.setattr(deployment.getpass, "getpass", lambda *a: SUBSCRIPTION)
    assert deployment.private_subscription() == SUBSCRIPTION


@pytest.mark.parametrize("field", ["registries", "identitySettings", "app", "environment"])
@pytest.mark.parametrize("uppercase", [False, True])
def test_resource_id_case_compatibility(field: str, uppercase: bool) -> None:
    """Full identity/environment paths accept case alone without changing raw evidence."""
    state = observed()
    app = state["app"]
    if field == "app":
        entries = app["identity"]["userAssignedIdentities"]
        key = next(iter(entries))
        app["identity"]["userAssignedIdentities"] = {key.upper() if uppercase else key: {}}
    elif field == "environment":
        key = "environmentId" if "environmentId" in app["properties"] else "managedEnvironmentId"
        value = app["properties"][key]
        app["properties"][key] = value.upper() if uppercase else value
    else:
        entry = app["properties"]["configuration"][field][0]
        if uppercase:
            entry["identity"] = entry["identity"].upper()
    original = copy.deepcopy(state)
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert state == original


@pytest.mark.parametrize("bad", [None, True, 0, [], {}, "", "suffix", "trailing", "space",
                                 "subscription", "group", "provider", "type", "name", "path"])
def test_registry_identity_fail_closed(bad: object) -> None:
    """Malformed IDs and any changed authority/path segment cannot pass."""
    state = observed()
    entry = state["app"]["properties"]["configuration"]["registries"][0]
    value = entry["identity"]
    parts = value.split("/")
    index = {"subscription": 2, "group": 4, "provider": 6, "type": 7, "name": 8}
    if isinstance(bad, str) and bad in index:
        parts[index[bad]] = "different"
        bad = "/".join(parts)
    elif bad == "suffix":
        bad = value.split("/providers/")[1]
    elif bad == "trailing":
        bad = value + "/"
    elif bad == "space":
        bad = " " + value
    elif bad == "path":
        bad = value + "/extra/name"
    entry["identity"] = bad
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("value", [None, {"enabled": False}])
def test_disabled_dapr_observations(value: object) -> None:
    """Diagnosed null and explicit false are disabled; the fixture also covers absence."""
    state = observed()
    state["app"]["properties"]["configuration"]["dapr"] = value
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("value", [True, False, 0, "", "false", [], {},
                                 {"enabled": True}, {"enabled": None}, {"enabled": 0}])
def test_unrecognized_dapr_fails_closed(value: object) -> None:
    """Falsey scalars and mappings without explicit boolean false cannot disable Dapr."""
    state = observed()
    state["app"]["properties"]["configuration"]["dapr"] = value
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("server", ["upper", "suffix"])
def test_registry_hostname_stays_exact(server: str) -> None:
    """Resource-ID compatibility must not relax hostname or generic subset comparisons."""
    state = observed()
    entry = state["app"]["properties"]["configuration"]["registries"][0]
    original = entry["server"]
    entry["server"] = original.upper() if server == "upper" else original + ".example"
    assert not subset({"identity": "ABC"}, {"identity": "abc"})
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


def test_diagnosed_registry_and_dapr_combination() -> None:
    """The original short-circuit failure is repaired with both Azure differences present."""
    state = observed()
    settings = state["app"]["properties"]["configuration"]
    settings["registries"][0].update(identity=state["identity"]["id"].upper(),
                                      passwordSecretRef=None, username=None)
    settings["dapr"] = None
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


PROBE_ORDERS = list(permutations(range(3)))


@pytest.mark.parametrize("app_order", PROBE_ORDERS)
@pytest.mark.parametrize("revision_order", PROBE_ORDERS)
def test_probe_order_permutations(app_order: tuple[int, ...],
                                  revision_order: tuple[int, ...]) -> None:
    """Every independent app/revision probe order passes without mutating observations."""
    state = observed()
    templates = [state["app"]["properties"]["template"],
                 state["revisions"][0]["properties"]["template"]]
    for template, order in zip(templates, (app_order, revision_order), strict=True):
        probes = template["containers"][0]["probes"]
        template["containers"][0]["probes"] = [probes[i] for i in order]
    original = copy.deepcopy(state)
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert state == original


@pytest.mark.parametrize("target", ["app", "revision", "both"])
@pytest.mark.parametrize("damage", [
    "missing-0", "missing-1", "missing-2", "duplicate-0", "duplicate-1", "duplicate-2",
    "fourth", "unknown", "entry-null", "entry-list", "entry-scalar", "entry-empty",
    "type-list", "type-absent", "type-null", "absent", "null", "mapping", "scalar",
    "path", "port", "scheme", "initialDelaySeconds", "periodSeconds", "timeoutSeconds",
    "failureThreshold", "successThreshold", "extra", "boolean-threshold",
])
def test_probe_order_security_boundaries(target: str, damage: str) -> None:
    """Order compatibility preserves exact probe cardinality, fields, values and types."""
    state = observed()
    templates = []
    if target in ("app", "both"):
        templates.append(state["app"]["properties"]["template"])
    if target in ("revision", "both"):
        templates.append(state["revisions"][0]["properties"]["template"])
    for template in templates:
        item = template["containers"][0]
        probes = item["probes"]
        if damage.startswith("missing-"):
            del probes[int(damage[-1])]
        elif damage.startswith("duplicate-"):
            index = int(damage[-1])
            probes[(index + 1) % 3] = copy.deepcopy(probes[index])
        elif damage == "fourth":
            probes.append({"type": "Unexpected"})
        elif damage == "unknown":
            probes[0]["type"] = "Unexpected"
        elif damage.startswith("entry-"):
            probes[0] = {"entry-null": None, "entry-list": [], "entry-scalar": "Startup",
                         "entry-empty": {}}[damage]
        elif damage == "type-list":
            probes[0]["type"] = []
        elif damage == "type-null":
            probes[0]["type"] = None
        elif damage == "type-absent":
            del probes[0]["type"]
        elif damage == "absent":
            del item["probes"]
        elif damage in ("null", "mapping", "scalar"):
            item["probes"] = {"null": None, "mapping": {}, "scalar": "Startup"}[damage]
        elif damage in ("path", "port", "scheme"):
            probes[0]["httpGet"][damage] = {"path": "/unapproved", "port": 9000,
                                           "scheme": "HTTPS"}[damage]
        elif damage == "extra":
            probes[0]["unexpected"] = "unapproved"
        elif damage == "boolean-threshold":
            probes[0]["successThreshold"] = True
        else:
            probes[0][damage] += 1
    original = copy.deepcopy(state)
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert state == original


def test_probe_order_leaves_other_lists_positional() -> None:
    """Neither ordinary lists nor nested container/rule lists acquire set semantics."""
    first, second = {"name": "first"}, {"name": "second"}
    assert not subset([first, second], [second, first])
    assert not subset({"containers": [first, second]}, {"containers": [second, first]})
    assert not subset({"rules": [first, second]}, {"rules": [second, first]})


@pytest.mark.parametrize("difference", ["ephemeralStorage", "revisionSuffix", "cooldownPeriod",
                                      "pollingInterval", "all"])
@pytest.mark.parametrize("omit", [False, True])
def test_revision_default_projection_compatibility(difference: str, omit: bool) -> None:
    """Server-filled app defaults need not appear in the revision's material projection."""
    state = observed()
    app = state["app"]["properties"]["template"]
    revision = state["revisions"][0]["properties"]["template"]
    fields = [(("containers", 0, "resources", "ephemeralStorage"), "1Gi"),
              (("revisionSuffix",), ""), (("scale", "cooldownPeriod"), 300),
              (("scale", "pollingInterval"), 30)]
    for path, default in fields:
        if difference not in (path[-1], "all"):
            continue
        app_target, revision_target = app, revision
        for key in path[:-1]:
            app_target, revision_target = app_target[key], revision_target[key]
        app_target[path[-1]] = default
        if not omit:
            revision_target[path[-1]] = None
    # Match the diagnosed mixed projection exactly in the compound case.
    if difference == "all" and not omit:
        del revision["containers"][0]["resources"]["ephemeralStorage"]
    original = copy.deepcopy(state)
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert state == original


@pytest.mark.parametrize("target", ["revision", "both"])
@pytest.mark.parametrize("path,value", [
    (("containers", 0, "image"), "unapproved:image"),
    (("containers", 0, "name"), "foreign"),
    (("containers", 0, "resources", "cpu"), 0.5),
    (("containers", 0, "resources", "cpu"), "0.25"),
    (("containers", 0, "resources", "memory"), "1Gi"),
    (("scale", "minReplicas"), 1),
    (("scale", "maxReplicas"), 3),
    (("scale", "rules", 0, "http", "metadata", "concurrentRequests"), "5"),
    (("scale", "rules", 0, "http", "metadata", "concurrentRequests"), 4),
    (("terminationGracePeriodSeconds",), 30),
    (("initContainers",), [{"name": "unapproved"}]),
    (("volumes",), [{"name": "unapproved"}]),
    (("serviceBinds",), [{"name": "unapproved"}]),
    (("containers", 0, "env"), [{"name": "UNAPPROVED", "value": "synthetic"}]),
    (("containers", 0, "command"), ["unapproved"]),
    (("containers", 0, "args"), ["unapproved"]),
    (("containers", 0, "volumeMounts"), [{"volumeName": "unapproved"}]),
])
def test_revision_material_contract_drift(target: str, path: tuple, value: object) -> None:
    """Revision drift fails even when both projections agree on unapproved material values."""
    state = observed()
    templates = [state["revisions"][0]["properties"]["template"]]
    if target == "both":
        templates.append(state["app"]["properties"]["template"])
    for template in templates:
        item = template
        for key in path[:-1]:
            item = item[key]
        item[path[-1]] = copy.deepcopy(value)
    original = copy.deepcopy(state)
    with pytest.raises(VerificationError):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    assert state == original


@pytest.mark.parametrize("field,value", [
    ("name", "other"), ("healthState", "Unhealthy"), ("runningState", "Degraded"),
    ("runningState", "SyntheticState"), ("runningState", None), ("trafficWeight", 0),
    ("provisioningState", "Failed"), ("active", False), ("ambiguous", True),
])
def test_revision_material_repair_preserves_state_gate(field: str, value: object) -> None:
    """Material projection compatibility cannot relax any of the six revision-state operands."""
    state = observed()
    revision = state["revisions"][0]
    if field == "ambiguous":
        state["revisions"].append(copy.deepcopy(revision))
    elif field == "name":
        revision["name"] = CONFIG.names["app"] + "--other"
    else:
        revision["properties"][field] = value
    with pytest.raises(VerificationError, match="Active revision is unhealthy"):
        validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)


@pytest.mark.parametrize("running_state", ["Running", "ScaledToZero", "RunningAtMaxScale"])
def test_revision_running_states_from_approved_contract(running_state: str) -> None:
    """Only the contract-compatible running states pass, without mutating observations.

    ScaledToZero is the legitimate idle state produced by the approved deployment
    contract (azure_contract.scale, minReplicas == 0); a healthy, provisioned,
    fully weighted active revision in that state must not fail acceptance or
    trigger any warm-up workaround. Running remains the warm serving state, and
    RunningAtMaxScale is the platform's legitimate fully-running spelling when
    the API revision is at its two-replica ceiling (observed during the accepted
    bounded load exercise).
    """
    state = observed()
    state["revisions"][0]["properties"]["runningState"] = running_state
    original = copy.deepcopy(state)
    expected_fqdn = CONFIG.names["app"] + ".synthetic.southcentralus.azurecontainerapps.io"
    assert validate_state(CONFIG, DIGEST, state, SUBSCRIPTION) == expected_fqdn
    assert state == original


def test_reviewer_running_at_max_scale_is_legitimate() -> None:
    """A healthy reviewer revision at its one-replica ceiling passes validation.

    The approved reviewer scale contract (minReplicas == 1) keeps the single
    replica permanently at the replica ceiling, so the platform reports
    RunningAtMaxScale; the gate must accept it without mutating observations.
    """
    state = observed()
    state["reviewer_revisions"][0]["properties"]["runningState"] = "RunningAtMaxScale"
    original = copy.deepcopy(state)
    assert validate_reviewer_state(CONFIG, state, SUBSCRIPTION, REVIEWER_DIGEST) == (
        CONFIG.names["reviewer"] + ".synthetic.southcentralus.azurecontainerapps.io")
    assert state == original


@pytest.mark.parametrize("unit", ["api", "reviewer"])
@pytest.mark.parametrize("damage", ["unhealthy", "provisioning", "traffic"])
def test_running_at_max_scale_cannot_override_independent_gates(unit: str,
                                                                damage: str) -> None:
    """The legitimate spelling grants nothing beyond its own running-state gate."""
    state = observed()
    if unit == "api":
        target = state["revisions"][0]["properties"]
    else:
        target = state["reviewer_revisions"][0]["properties"]
    target["runningState"] = "RunningAtMaxScale"
    if damage == "unhealthy":
        target["healthState"] = "Unhealthy"
    elif damage == "provisioning":
        target["provisioningState"] = "Deploying"
    else:
        target["trafficWeight"] = 99
    if unit == "api":
        with pytest.raises(VerificationError):
            validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    else:
        with pytest.raises(VerificationError):
            validate_reviewer_state(CONFIG, state, SUBSCRIPTION, REVIEWER_DIGEST)


@pytest.mark.parametrize("unit", ["api", "reviewer"])
@pytest.mark.parametrize("spelling", ["RUNNINGATMAXSCALE", "RunningAtMaxScale ",
                                      " RunningAtMaxScale", "RunningAtMaxScale\n",
                                      "RunningAtMax"])
def test_running_at_max_scale_spelling_stays_exact(unit: str, spelling: str) -> None:
    """Near matches, whitespace and case variants of the new spelling fail closed."""
    state = observed()
    if unit == "api":
        state["revisions"][0]["properties"]["runningState"] = spelling
        with pytest.raises(VerificationError):
            validate_state(CONFIG, DIGEST, state, SUBSCRIPTION)
    else:
        state["reviewer_revisions"][0]["properties"]["runningState"] = spelling
        with pytest.raises(VerificationError):
            validate_reviewer_state(CONFIG, state, SUBSCRIPTION, REVIEWER_DIGEST)


@pytest.fixture(params=["primary", "linked"])
def evidence_topology(request: pytest.FixtureRequest, tmp_path: Path,
                      monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """Create real local Git metadata at unrelated synthetic checkout/worktree depths."""
    project = tmp_path / "academy" / "project"
    hooks = tmp_path / "empty-hooks"
    hooks.mkdir()
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("GIT_")}

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", f"core.hooksPath={hooks}", "-c", "commit.gpgsign=false",
                        "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
                        *args], capture_output=True, check=True, timeout=10, env=environment)

    def git_at(cwd: Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(cwd), "-c", f"core.hooksPath={hooks}",
                        "-c", "commit.gpgsign=false", "-c", "user.name=Synthetic",
                        "-c", "user.email=synthetic@example.invalid", *args],
                       capture_output=True, check=True, timeout=10, env=environment)

    git("init", "--quiet", f"--template={hooks}", str(project))
    project_module = project / "module-10" / "scripts" / "azure_deployment.py"
    project_module.parent.mkdir(parents=True)
    project_module.write_text("# synthetic verifier module\n", encoding="utf-8")
    git_at(project, "add", "module-10")
    git_at(project, "commit", "--quiet", "--allow-empty", "-m", "Synthetic topology")
    checkout = project
    if request.param == "linked":
        checkout = tmp_path / "academy" / "WORKTREES" / "extra" / "depth" / "review"
        git_at(project, "worktree", "add", "--quiet", "--detach", str(checkout))
    tracked_module = checkout / "module-10" / "scripts" / "azure_deployment.py"
    approved = project.parent / "EVIDENCE"
    approved.mkdir()
    monkeypatch.setattr(deployment, "ROOT", checkout / "module-10")
    monkeypatch.setattr(deployment, "__file__", str(tracked_module))
    return project, checkout, approved


def test_evidence_topology_accepts_canonical_destination(
        evidence_topology: tuple[Path, Path, Path]) -> None:
    """Both actual Git topologies resolve the same approved external project sibling."""
    _, _, approved = evidence_topology
    output = approved / "synthetic-new.json"
    assert deployment.evidence_root() == approved.resolve()
    assert deployment.destination(output) == output.resolve()
    assert not output.exists()


@pytest.mark.parametrize("target", ["primary", "checkout", "sibling", "worktrees-evidence",
                                    "prefix", "traversal", "existing"])
def test_evidence_topology_rejects_unapproved_destinations(
        evidence_topology: tuple[Path, Path, Path], target: str) -> None:
    """Repository paths, arbitrary evidence lookalikes, traversal and existing files fail."""
    project, checkout, approved = evidence_topology
    paths = {"primary": project / "internal.json", "checkout": checkout / "internal.json",
             "sibling": project.parent / "other" / "EVIDENCE" / "new.json",
             "worktrees-evidence": project.parent / "WORKTREES" / "EVIDENCE" / "new.json",
             "prefix": approved.with_name("EVIDENCE-other") / "new.json",
             "traversal": approved / ".." / "escape.json",
             "existing": approved / "existing.json"}
    paths["existing"].write_text("existing artifact")
    with pytest.raises(ValueError):
        deployment.destination(paths[target])
    assert paths["existing"].read_text() == "existing artifact"


@pytest.mark.parametrize("placement", ["root", "child"])
def test_evidence_topology_rejects_symlink_escape(
        evidence_topology: tuple[Path, Path, Path], placement: str) -> None:
    """Neither the approved evidence root nor a child may redirect writes outside policy."""
    project, _, approved = evidence_topology
    outside = project.parent / "elsewhere"
    outside.mkdir()
    link = approved if placement == "root" else approved / "redirect"
    if placement == "root":
        approved.rmdir()
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        # Windows directory junctions exercise the same Path.resolve containment
        # boundary without requiring the optional symlink privilege.
        if sys.platform != "win32":
            raise
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    with pytest.raises(ValueError):
        deployment.destination(link / "new.json")
    assert not (outside / "new.json").exists()


def test_evidence_topology_ignores_git_environment_overrides(
        evidence_topology: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Operator Git environment settings cannot choose another evidence authority."""
    _, checkout, approved = evidence_topology
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"):
        monkeypatch.setenv(key, str(checkout / "untrusted-private-override"))
    assert deployment.evidence_root() == approved.resolve()
    assert os.environ["GIT_DIR"].endswith("untrusted-private-override")


@pytest.mark.parametrize("bad", ["relative", "other-top", "other-common", "extra-line",
                                 "timeout", "unavailable"])
def test_evidence_topology_ambiguous_metadata_fails_closed(
        evidence_topology: tuple[Path, Path, Path], bad: str,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Unavailable, malformed or inconsistent Git relationships never select a guessed root."""
    project, checkout, _ = evidence_topology

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        if bad == "timeout":
            raise subprocess.TimeoutExpired(command, 5, stderr="private-sentinel")
        if bad == "unavailable":
            raise OSError("private-sentinel")
        responses = {"relative": "relative\n.git\n",
                     "other-top": f"{project.parent}\n{project / '.git'}\n",
                     "other-common": f"{checkout}\n{project}\n",
                     "extra-line": f"{checkout}\n{project / '.git'}\nprivate-sentinel\n"}
        return subprocess.CompletedProcess(command, 0, responses[bad], "private-sentinel")

    monkeypatch.setattr(deployment.subprocess, "run", run)
    with pytest.raises(ValueError, match="Cannot establish the trusted project evidence boundary"):
        deployment.evidence_root()


def test_evidence_topology_failure_keeps_sanitized_stage(
        evidence_topology: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    """Git errors keep pre-validation attribution without paths or arbitrary exception text."""
    _, _, approved = evidence_topology

    def unavailable(*args: object, **kwargs: object) -> None:
        raise OSError("private-sentinel " + str(approved))

    monkeypatch.setattr(deployment.subprocess, "run", unavailable)
    monkeypatch.setattr(deployment, "verify", lambda *a: pytest.fail("Verifier reached"))
    monkeypatch.setattr(deployment, "private_subscription",
                        lambda **kw: pytest.fail("Stdin reached"))
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--digest", DIGEST,
                        "--verify-cloud", "--reviewer-digest", REVIEWER_DIGEST,
                        "--output", str(approved / "never.json")])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1
    transcript = capsys.readouterr().err
    assert "Pre-verification input/configuration validation failed" in transcript
    assert "private-sentinel" not in transcript and str(approved) not in transcript
    assert not (approved / "never.json").exists()


def test_evidence_topology_exclusive_create_preserved(
        evidence_topology: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    """A file created after destination validation cannot be overwritten or report success."""
    _, _, approved = evidence_topology
    output = approved / "race.json"

    def render(*args: object) -> dict:
        output.write_text("concurrent artifact")
        return {}

    monkeypatch.setattr(deployment, "arm_template", render)
    monkeypatch.setattr(sys, "argv", ["azure_deployment", "--suffix", CONFIG.suffix,
                        "--reviewer-cidr", CONFIG.reviewer_cidr, "--render", "foundation",
                        "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        deployment.main()
    assert error.value.code == 1
    assert output.read_text() == "concurrent artifact"
    captured = capsys.readouterr()
    assert "Success evidence could not be persisted" in captured.err
    assert "rendered" not in captured.out


@pytest.fixture()
def synthetic_git(tmp_path: Path) -> Callable[..., None]:
    """Run real local Git commands with a fixed synthetic identity and no hook effects."""
    hooks = tmp_path / "attack-hooks"
    hooks.mkdir()
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("GIT_")}

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", f"core.hooksPath={hooks}", "-c", "commit.gpgsign=false",
                        "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
                        *args], capture_output=True, check=True, timeout=10, env=environment)

    return git


def _tracked_module(git: Callable[..., None], repo: Path) -> Path:
    """Track a synthetic verifier module in a real Git repository and return its path."""
    module = repo / "module-10" / "scripts" / "azure_deployment.py"
    module.parent.mkdir(parents=True)
    module.write_text("# synthetic verifier module\n", encoding="utf-8")
    git("-C", str(repo), "add", "module-10")
    git("-C", str(repo), "commit", "--quiet", "--allow-empty", "-m", "Synthetic topology")
    return module


def _registered_dir(project: Path, checkout: Path) -> Path:
    """Locate the Git worktree registration of a linked checkout inside its common dir."""
    return next(candidate for candidate in (project / ".git" / "worktrees").iterdir()
                if candidate.is_dir() and (candidate / "gitdir").is_file()
                and (Path((candidate / "gitdir").read_text(encoding="utf-8").strip())
                     == checkout / ".git"))


def test_evidence_rejects_separate_git_directory_layouts(
        tmp_path: Path, synthetic_git: Callable[..., None]) -> None:
    """Real separate Git directories cannot export the evidence boundary, named or not."""
    for store in (tmp_path / "attacker" / "department", tmp_path / "attacker" / "variant" / ".git"):
        checkout = store.parent / "checkout"
        synthetic_git("init", "--quiet", "--separate-git-dir", str(store), str(checkout))
        module = _tracked_module(synthetic_git, checkout)
        with pytest.raises(ValueError, match="Cannot establish the trusted project evidence"):
            deployment.trusted_evidence(checkout, module)
        assert module.exists() and not (store.parent / "EVIDENCE").exists()


def test_evidence_rejects_redirected_common_directory(
        tmp_path: Path, synthetic_git: Callable[..., None]) -> None:
    """A redirected common-directory binding inside real metadata fails closed."""
    redirected = tmp_path / "cluster" / "external-store"
    checkout = tmp_path / "cluster" / "checkout"
    synthetic_git("init", "--quiet", "--separate-git-dir", str(redirected), str(checkout))
    module = _tracked_module(synthetic_git, checkout)
    victim = tmp_path / "far" / "community"
    synthetic_git("init", "--quiet", str(victim))
    (redirected / "commondir").write_text(str(victim / ".git"), encoding="utf-8")
    with pytest.raises(ValueError, match="Cannot establish the trusted project evidence"):
        deployment.trusted_evidence(checkout, module)
    assert not (victim / "EVIDENCE").exists()


def test_evidence_rejects_tampered_worktree_common_directory(
        tmp_path: Path, synthetic_git: Callable[..., None]) -> None:
    """A tampered linked-worktree commondir cannot move the authenticated common."""
    project = tmp_path / "academy" / "project"
    synthetic_git("init", "--quiet", str(project))
    _tracked_module(synthetic_git, project)
    checkout = tmp_path / "academy" / "deeper" / "review"
    synthetic_git("-C", str(project), "worktree", "add", "--quiet", "--detach", str(checkout))
    registration = _registered_dir(project, checkout)
    foreign = tmp_path / "swamp" / "other-repo"
    synthetic_git("init", "--quiet", str(foreign))
    (registration / "commondir").write_text(str(foreign / ".git"), encoding="utf-8")
    module = checkout / "module-10" / "scripts" / "azure_deployment.py"
    with pytest.raises(ValueError, match="Cannot establish the trusted project evidence"):
        deployment.trusted_evidence(checkout, module)
    assert not (foreign / "EVIDENCE").exists()


def test_evidence_rejects_foreign_repository_common(
        tmp_path: Path, synthetic_git: Callable[..., None]) -> None:
    """A consistent worktree of an unrelated repository is not the module's repository."""
    foreign = tmp_path / "foreign" / "project"
    synthetic_git("init", "--quiet", str(foreign))
    synthetic_git("-C", str(foreign), "commit", "--quiet", "--allow-empty",
                  "-m", "Unrelated repository")
    checkout = tmp_path / "foreign" / "worktrees" / "review"
    synthetic_git("-C", str(foreign), "worktree", "add", "--quiet", "--detach", str(checkout))
    module = checkout / "module-10" / "scripts" / "azure_deployment.py"
    module.parent.mkdir(parents=True)
    module.write_text("# untracked synthetic module\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Cannot establish the trusted project evidence"):
        deployment.trusted_evidence(checkout, module)
    assert not (foreign / "EVIDENCE").exists()


class _SyntheticFloodStream(httpx.AsyncByteStream):
    """Deterministic multi-chunk async byte stream for bounded-read coverage."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk


def test_https_never_uses_the_implicated_stream_context_manager(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The corrected mechanism must not re-enter the reproduced-hanging CM path."""
    original = httpx.AsyncClient
    request_id = "b" * 32

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https" and request.headers["X-Request-ID"] == request_id
        if request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "mode": "deterministic"})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})

    calls = []

    def client(**kwargs: object) -> httpx.AsyncClient:
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        assert kwargs["timeout"] == 60
        built = original(**kwargs, transport=httpx.MockTransport(respond))
        real_send = built.send

        async def send(request: httpx.Request, **send_kwargs: object) -> httpx.Response:
            assert send_kwargs.get("stream") is True
            calls.append(request)
            return await real_send(request, **send_kwargs)

        monkeypatch.setattr(built, "send", send)
        monkeypatch.setattr(built, "stream",
                            lambda *a, **kw: pytest.fail(
                                "The reproduced-hanging stream context manager was re-entered."))
        return built

    monkeypatch.setattr(deployment.httpx, "AsyncClient", client)
    deployment.https_checks("synthetic.azurecontainerapps.io", request_id)
    assert len(calls) == 5


def test_https_raw_flood_is_capped_before_buffering(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hostile multi-chunk stream cannot exceed the 64 KiB consumption bound."""
    original = httpx.AsyncClient
    request_id = "b" * 32
    flood = [b"x" * 4096] * 20
    assert 4096 * 20 > 65536

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            return httpx.Response(200, stream=_SyntheticFloodStream(flood),
                                  headers={"Content-Length": str(4096 * 20)})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})

    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(respond)))
    with pytest.raises(VerificationError) as error:
        deployment.https_checks("synthetic.azurecontainerapps.io", request_id)
    assert str(error.value) == ("HTTP response exceeded acceptance bound "
                                "for (cloud-liveness).")
    for leak in ("hostile", SUBSCRIPTION, "E:/", request_id):
        assert leak not in str(error.value)


def test_https_exact_cap_stream_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stream at exactly the accepted bound completes without rejection."""
    original = httpx.AsyncClient
    request_id = "b" * 32
    live_body = json.dumps({"status": "alive", "mode": "deterministic"}).encode("ascii")
    padding = b" " * (65536 - len(live_body))
    chunks = [live_body, padding]
    assert len(live_body) + len(padding) == 65536

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            return httpx.Response(200, stream=_SyntheticFloodStream(chunks),
                                  headers={"Content-Length": str(65536)})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})

    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(respond)))
    deployment.https_checks("synthetic.azurecontainerapps.io", request_id)


def test_https_encoded_response_is_not_decompressed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Declared encodings are never decoded: raw bytes fail JSON parsing fail-closed."""
    original = httpx.AsyncClient
    request_id = "b" * 32
    import gzip as gzip_module
    compressed = gzip_module.compress(
        json.dumps({"status": "alive", "mode": "deterministic"}).encode("ascii"))

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            return httpx.Response(200, stream=_SyntheticFloodStream([compressed]),
                                  headers={"Content-Encoding": "gzip",
                                           "Content-Length": str(len(compressed))})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})

    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(respond)))
    with pytest.raises(VerificationError, match="receiving/JSON parsing"):
        deployment.https_checks("synthetic.azurecontainerapps.io", request_id)


def test_https_none_cached_content_follows_streaming_path(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A response with a None _content attribute streams instead of raising TypeError."""
    original = httpx.AsyncClient
    request_id = "b" * 32

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            response = httpx.Response(
                200, stream=_SyntheticFloodStream(
                    [json.dumps({"status": "alive",
                                 "mode": "deterministic"}).encode("ascii")]),
                headers={"Content-Length": "40"})
            response._content = None
            return response
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})

    monkeypatch.setattr(deployment.httpx, "AsyncClient", lambda **kw:
                        original(**kw, transport=httpx.MockTransport(respond)))
    deployment.https_checks("synthetic.azurecontainerapps.io", request_id)


def test_https_wall_clock_deadline_is_sixty_seconds_per_request(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """All five HTTPS requests run under exactly the approved 60-second deadline.

    Records every asyncio.timeout instantiation during the acceptance flow:
    a regression to 30 seconds, any other bound, or deadline removal fails.
    """
    real_timeout = deployment.asyncio.timeout
    recorded = []

    def recording_timeout(seconds: object) -> object:
        recorded.append(seconds)
        return real_timeout(seconds)

    monkeypatch.setattr(deployment.asyncio, "timeout", recording_timeout)
    original = httpx.AsyncClient
    request_id = "b" * 32

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https" and request.headers["X-Request-ID"] == request_id
        if request.url.path.startswith("/health/"):
            return httpx.Response(200, json={"status": "alive" if
                request.url.path.endswith("live") else "ready", "mode": "deterministic"})
        if json.loads(request.content)["text"] == "":
            return httpx.Response(422, json={
                "code": "invalid_request", "request_id": request_id,
                "message": "Request does not satisfy the input contract."})
        return httpx.Response(200, json={"word_count": 4, "keywords": ["beta", "alpha", "gamma"],
                                         "evidence": "deterministic", "request_id": request_id})

    def client(**kwargs: object) -> httpx.AsyncClient:
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        assert kwargs["timeout"] == 60
        return original(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(deployment.httpx, "AsyncClient", client)
    deployment.https_checks("synthetic.azurecontainerapps.io", request_id)
    assert recorded == [60, 60, 60, 60, 60]
