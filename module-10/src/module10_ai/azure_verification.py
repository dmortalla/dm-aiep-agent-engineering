"""Fail-closed interpretation of untrusted Azure observations; no cloud authority."""

import re
from datetime import UTC, datetime
from uuid import UUID

from module10_ai.azure_contract import (
    ACR_PULL,
    REGION,
    TAGS,
    AzureConfig,
    container,
    ingress,
    reviewer_container,
    reviewer_ingress,
    reviewer_scale,
    scale,
)


class VerificationError(ValueError):
    """Fixed actionable failure without reflecting cloud identifiers or raw responses."""


def require(condition: bool, message: str) -> None:
    """Fail closed using application-controlled diagnostic text."""
    if not condition:
        raise VerificationError(message)


def canonical_region(value: object) -> str:
    """Canonicalize only the approved Azure region's exact known representations.

    Azure resource providers may return the programmatic name or display name.
    Unknown values and malformed types fail without reflecting raw observations.
    """
    require(type(value) is str and value in (REGION, "South Central US"),
            "Resource location must be the approved South Central US region.")
    return REGION


def canonical_transport(value: object) -> str:
    """Accept only the contract spelling and explicitly approved Azure HTTP spelling.

    All other types, protocols, capitalization and whitespace fail closed.
    This changes only observation interpretation, never the deployment contract.
    """
    require(type(value) is str and value in ("http", "Http"),
            "Ingress transport must be the approved HTTP transport.")
    return "http"


def subset(actual: object, expected: object) -> bool:
    """Match required ARM fields while allowing server-populated read-only defaults."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and subset(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            subset(a, b) for a, b in zip(actual, expected, strict=True))
    return type(actual) is type(expected) and actual == expected


def identifier(value: object) -> str:
    """Require a canonical nonzero UUID without reflecting private input in errors."""
    try:
        require(type(value) is str, "Require a canonical nonzero UUID identifier.")
        parsed = UUID(value)
        require(str(parsed) == value.lower() and parsed.int != 0,
                "Require a canonical nonzero UUID identifier.")
        return str(parsed)
    except (ValueError, AttributeError) as exc:
        raise VerificationError("Require a canonical nonzero UUID identifier.") from exc


def resource_id(value: object) -> str:
    """Validate subscription-scoped IDs used by this contract and normalize casing.

    Full paths retain every segment; no trimming, suffix matching or arbitrary
    string normalization is permitted. Raw observation mappings remain untouched.
    """
    segment = r"[A-Za-z0-9_().-]+"
    provider_path = rf"/providers/{segment}(?:/{segment}/{segment})+"
    pattern = (rf"/subscriptions/([0-9A-Fa-f-]+)"
               rf"(?:/resourceGroups/{segment}(?:{provider_path})?|{provider_path})")
    require(type(value) is str and re.fullmatch(pattern, value, re.IGNORECASE | re.ASCII)
            is not None, "Require a complete subscription-scoped Azure resource ID.")
    require(all(part not in (".", "..") for part in value.split("/")),
            "Require a complete subscription-scoped Azure resource ID.")
    identifier(value.split("/")[2])
    return value.lower()


def identity_entries(actual: object, expected: list[dict]) -> bool:
    """Compare copied identity references while keeping all other fields exact."""
    if type(actual) is not list or len(actual) != len(expected):
        return False
    projected = []
    for entry in actual:
        if type(entry) is not dict or "identity" not in entry:
            return False
        projected.append({**entry, "identity": resource_id(entry["identity"])})
    required = [{**entry, "identity": resource_id(entry["identity"])} for entry in expected]
    return subset(projected, required)


def dapr_disabled(value: object) -> bool:
    """Accept absent/null or explicitly disabled Dapr, rejecting ambiguous values."""
    return value is None or (type(value) is dict and value.get("enabled") is False)


# The approved deployment contract (azure_contract.scale, minReplicas == 0) makes
# ScaledToZero a legitimate idle running state for a healthy, provisioned, fully
# weighted active revision, and the API's two-replica ceiling makes
# RunningAtMaxScale the platform's legitimate fully-running spelling there
# (observed at both replicas during the accepted bounded load exercise). Only
# these acceptance-compatible states pass; unknown, malformed, transitional,
# degraded or failed values fail closed.
LEGITIMATE_RUNNING_STATES = ("Running", "ScaledToZero", "RunningAtMaxScale")

# The approved reviewer scale contract (reviewer_scale, minReplicas == 1) keeps
# its single replica permanently at the replica ceiling, so the platform
# legitimately reports RunningAtMaxScale for a healthy reviewer revision
# (observed as a stable value). An idle reviewer remains an unexplained
# condition and fails closed, unlike the accepted API contract.
LEGITIMATE_REVIEWER_RUNNING_STATES = ("Running", "RunningAtMaxScale")


def validate_roles(state: dict, principal: str, registry_id: str, subscription: str) -> None:
    """Require both complete CLI lists to agree on exactly the permitted assignment.

    The subscription list covers sibling resources/groups; the registry-scoped
    list additionally covers inherited assignments above the subscription.
    CLI pagination is consumed by the list commands, never accepted as raw pages.
    """
    expected_role = f"/subscriptions/{subscription}/providers/Microsoft.Authorization/" \
                    f"roleDefinitions/{ACR_PULL}"
    assignment_ids = []
    for key in ("roles", "inherited_roles"):
        roles = state[key]
        require(type(roles) is list and len(roles) == 1 and type(roles[0]) is dict,
                "Require complete subscription and inherited RBAC lists with only AcrPull.")
        role = roles[0]
        require(identifier(role["principalId"]) == principal
                and resource_id(role["scope"]) == resource_id(registry_id)
                and resource_id(role["roleDefinitionId"]) == resource_id(expected_role)
                and role["principalType"] == "ServicePrincipal"
                and not role.get("condition")
                and not role.get("delegatedManagedIdentityResourceId"),
                "Pull identity must have only the intended registry-scoped AcrPull authority.")
        assignment_id = role["id"]
        prefix = registry_id + "/providers/Microsoft.Authorization/roleAssignments/"
        require(type(assignment_id) is str
                and assignment_id.lower().startswith(prefix.lower()),
                "RBAC assignment identity/scope differs.")
        identifier(assignment_id[len(prefix):])
        assignment_ids.append(resource_id(assignment_id))
    require(assignment_ids[0] == assignment_ids[1], "RBAC observations disagree; rerun collection.")


def validate_probes(actual: object, expected: list[dict]) -> list[dict]:
    """Validate exact probe mappings by type and return a new canonically ordered list.

    Only probe order is non-semantic. Type-strict subset matching plus exact
    mapping equality rejects additional fields and bool/int substitutions.
    """
    message = "Probes must exactly match the approved paths, ports, timing and fields."
    require(type(actual) is list and len(actual) == 3, message)
    by_type = {}
    for probe in actual:
        require(type(probe) is dict and type(probe.get("type")) is str, message)
        kind = probe["type"]
        require(kind in ("Startup", "Readiness", "Liveness") and kind not in by_type, message)
        by_type[kind] = probe
    ordered = [by_type[probe["type"]] for probe in expected]
    require(subset(ordered, expected) and ordered == expected, message)
    return ordered


def probe_template(actual: object, expected_probes: list[dict]) -> dict:
    """Project only container probe ordering, retaining raw observations and all fields."""
    require(type(actual) is dict and type(actual.get("containers")) is list,
            "Template containers must be an observation list.")
    containers = []
    for item in actual["containers"]:
        require(type(item) is dict, "Container must be an observation mapping.")
        containers.append({**item, "probes": validate_probes(item.get("probes"), expected_probes)})
    return {**actual, "containers": containers}


def validate_state(config: AzureConfig, digest: str, state: dict,
                   expected_subscription: str) -> str:
    """Validate a fresh complete cloud snapshot and return only its safe FQDN.

    Args:
        config: Approved naming and ingress contract.
        digest: Operator-reviewed registry manifest identity.
        state: Raw read-only observations held only in memory.
        expected_subscription: Independent operator-selected UUID, never persisted.

    Returns:
        Validated Container Apps hostname for bounded HTTPS acceptance.

    Raises:
        VerificationError: Any resource, security, revision or cost contract differs.
    """
    n = config.names
    image = config.image(digest)
    subscription = identifier(expected_subscription)
    try:
        kinds = {"registry": "Microsoft.ContainerRegistry/registries",
                 "workspace": "Microsoft.OperationalInsights/workspaces",
                 "environment": "Microsoft.App/managedEnvironments",
                 "app": "Microsoft.App/containerApps",
                 "reviewer": "Microsoft.App/containerApps",
                 "identity": "Microsoft.ManagedIdentity/userAssignedIdentities"}
        expected = {(n[key], kind.lower()) for key, kind in kinds.items()}
        observed = {(r["name"], r["type"].lower()) for r in state["inventory"]
                    if r["type"].lower() != "microsoft.authorization/roleassignments"}
        require(observed == expected and len(state["inventory"]) <= 7,
                "Resource inventory differs; inspect the dedicated Module 10 group.")
        group = state["group"]
        require(group["name"] == n["group"] and canonical_region(group["location"]) == REGION
                and subset(group["tags"], TAGS), "Resource-group ownership/region differs.")
        group_id = f"/subscriptions/{subscription}/resourceGroups/{n['group']}"
        require(resource_id(group["id"]) == resource_id(group_id),
                "Resource group is outside the independently expected subscription.")
        prefix = group_id + "/providers/"
        for key, kind in kinds.items():
            item = state[key]
            require(resource_id(item["id"]) == resource_id(prefix + kind + "/" + n[key])
                    and item["name"] == n[key] and canonical_region(item["location"]) == REGION
                    and subset(item["tags"], TAGS), "Resource ownership/region/tags differ.")
        registry = state["registry"]
        require(registry["sku"]["name"] == "Basic"
                and registry["properties"]["adminUserEnabled"] is False
                and not registry["properties"].get("anonymousPullEnabled", False)
                and registry["properties"]["provisioningState"] == "Succeeded"
                and registry["properties"]["loginServer"] == n["registry"] + ".azurecr.io",
                "ACR security/tier/state differs.")
        require(state["arm_auth"] == {"status": "enabled"},
                "ACR must permit ARM audience authentication for managed identity.")
        require(state["manifest"]["digest"] == digest,
                "ACR manifest identity differs from the reviewed digest.")
        workspace = state["workspace"]["properties"]
        require(workspace["sku"]["name"] == "PerGB2018"
                and workspace["retentionInDays"] == 30
                and workspace["workspaceCapping"]["dailyQuotaGb"] == 0.1
                and workspace["provisioningState"] == "Succeeded",
                "Log Analytics retention/ingestion/state differs.")
        environment = state["environment"]["properties"]
        require(environment["provisioningState"] == "Succeeded"
                and subset(environment["workloadProfiles"], [{"name": "Consumption",
                    "workloadProfileType": "Consumption"}])
                and not environment.get("vnetConfiguration")
                and not environment.get("zoneRedundant", False),
                "Environment must use the approved minimal Consumption configuration.")
        logs = environment["appLogsConfiguration"]
        require(logs["destination"] == "log-analytics"
                and logs["logAnalyticsConfiguration"]["customerId"] == workspace["customerId"],
                "Environment logs are not connected to the owned workspace.")
        identity_id = state["identity"]["id"]
        principal = identifier(state["identity"]["properties"]["principalId"])
        validate_roles(state, principal, registry["id"], subscription)
        app = state["app"]
        require(app["identity"]["type"] == "UserAssigned"
                and type(app["identity"]["userAssignedIdentities"]) is dict
                and len(app["identity"]["userAssignedIdentities"]) == 1
                and {resource_id(key) for key in app["identity"]["userAssignedIdentities"]}
                == {resource_id(identity_id)},
                "Container App identity differs.")
        props = app["properties"]
        require(resource_id(props.get("environmentId", props.get("managedEnvironmentId")))
                == resource_id(state["environment"]["id"])
                and props["workloadProfileName"] == "Consumption"
                and props["provisioningState"] == "Succeeded", "App environment/state differs.")
        settings = props["configuration"]
        require(type(settings["ingress"]) is dict, "Ingress must be an observation mapping.")
        # Copy only this mapping so the raw observation remains unchanged.
        observed_ingress = dict(settings["ingress"])
        observed_ingress["transport"] = canonical_transport(settings["ingress"]["transport"])
        require(settings["activeRevisionsMode"] == "Single"
                and settings["maxInactiveRevisions"] == 2
                and subset(observed_ingress, ingress(config.reviewer_cidr))
                and identity_entries(settings["registries"], [
                    {"server": n["registry"] + ".azurecr.io", "identity": identity_id}])
                and identity_entries(settings["identitySettings"], [{"identity": identity_id,
                                                           "lifecycle": "None"}])
                and not settings.get("secrets") and dapr_disabled(settings.get("dapr")),
                "App ingress/identity/revisions/security differs.")
        require(not settings["ingress"].get("additionalPortMappings")
                and not settings["ingress"].get("customDomains"), "Unexpected ingress exposure.")
        require(all(not r.get("username") and not r.get("passwordSecretRef")
                    for r in settings["registries"]),
                "Registry password authentication is forbidden.")
        expected_container = container(image)

        def validate_template(actual: object) -> None:
            """Check each Azure projection against the same trusted material contract."""
            template = probe_template(actual, expected_container["probes"])
            # Azure may return 0.25 as a float (the contract uses a float too).
            require(subset(template["containers"], [expected_container])
                    and subset(template["scale"], scale())
                    and template["terminationGracePeriodSeconds"] == 15
                    and not template.get("initContainers") and not template.get("volumes")
                    and not template.get("serviceBinds"),
                    "App compute/probes/scaling/image differs.")
            for item in template["containers"]:
                require(not any(item.get(key) for key in
                                ("env", "command", "args", "volumeMounts")),
                        "Runtime overrides are forbidden; deploy the accepted Docker workload.")

        validate_template(props["template"])
        revision = props["latestRevisionName"]
        require(re.fullmatch(re.escape(n["app"]) + r"--[a-z0-9-]{1,64}", revision) is not None
                and props["latestReadyRevisionName"] == revision,
                "Latest revision is not the ready revision.")
        revisions = state["revisions"]
        active = [r for r in revisions if r["properties"]["active"]]
        require(len(active) == 1 and active[0]["name"] == revision
                and active[0]["properties"]["healthState"] == "Healthy"
                and active[0]["properties"]["runningState"] in LEGITIMATE_RUNNING_STATES
                and active[0]["properties"]["trafficWeight"] == 100
                and active[0]["properties"]["provisioningState"] == "Provisioned",
                "Active revision is unhealthy, ambiguous or differs from the app template.")
        validate_template(active[0]["properties"]["template"])
        fqdn = settings["ingress"]["fqdn"]
        require(isinstance(fqdn, str) and re.fullmatch(
            re.escape(n["app"]) + r"\.[a-z0-9-]+\.southcentralus\.azurecontainerapps\.io", fqdn
        ) is not None, "Unexpected Azure hostname; HTTP verification blocked.")
        return fqdn
    except (KeyError, TypeError, AttributeError) as exc:
        raise VerificationError(
            "Incomplete Azure observation; inspect CLI/API compatibility.") from exc


def validate_reviewer_state(config: AzureConfig, state: dict, expected_subscription: str,
                            digest: str) -> str:
    """Validate the separate reviewer unit and return only its safe FQDN.

    Args:
        config: Approved naming and ingress contract.
        state: Raw read-only observations held only in memory.
        expected_subscription: Independent operator-selected UUID, never persisted.
        digest: Operator-reviewed registry manifest identity of the reviewer image.

    Returns:
        Validated reviewer hostname for the bounded health check and the
        human-hosted demonstration.

    Raises:
        VerificationError: Any reviewer ownership, security, revision or
            scale contract differs. A healthy reviewer revision at its
            one-replica ceiling legitimately reports RunningAtMaxScale, while
            a ScaledToZero reviewer revision fails: the approved minimum of
            one replica makes an idle reviewer an unexplained condition,
            unlike the accepted API contract.
    """
    identifier(expected_subscription)
    image = config.reviewer_image(digest)
    n = config.names
    try:
        reviewer = state["reviewer"]
        require(reviewer["identity"]["type"] == "UserAssigned"
                and type(reviewer["identity"]["userAssignedIdentities"]) is dict
                and len(reviewer["identity"]["userAssignedIdentities"]) == 1
                and {resource_id(key) for key in reviewer["identity"]["userAssignedIdentities"]}
                == {resource_id(state["identity"]["id"])},
                "Reviewer container app identity differs.")
        props = reviewer["properties"]
        require(resource_id(props.get("environmentId", props.get("managedEnvironmentId")))
                == resource_id(state["environment"]["id"])
                and props["workloadProfileName"] == "Consumption"
                and props["provisioningState"] == "Succeeded",
                "Reviewer environment/state differs.")
        settings = props["configuration"]
        require(type(settings["ingress"]) is dict, "Reviewer ingress must be a mapping.")
        observed_ingress = dict(settings["ingress"])
        observed_ingress["transport"] = canonical_transport(settings["ingress"]["transport"])
        require(settings["activeRevisionsMode"] == "Single"
                and settings["maxInactiveRevisions"] == 2
                and subset(observed_ingress, reviewer_ingress(config.reviewer_cidr))
                and identity_entries(settings["registries"], [
                    {"server": n["registry"] + ".azurecr.io", "identity": state["identity"]["id"]}])
                and identity_entries(settings["identitySettings"], [
                    {"identity": state["identity"]["id"], "lifecycle": "None"}])
                and not settings.get("secrets") and dapr_disabled(settings.get("dapr")),
                "Reviewer ingress/identity/revisions/security differs.")
        require(not settings["ingress"].get("additionalPortMappings")
                and not settings["ingress"].get("customDomains"),
                "Unexpected reviewer ingress exposure.")
        require(all(not r.get("username") and not r.get("passwordSecretRef")
                    for r in settings["registries"]),
                "Reviewer registry password authentication is forbidden.")
        require(state["reviewer_manifest"]["digest"] == digest,
                "Reviewer registry manifest identity differs from the reviewed digest.")

        def validate_template(actual: object) -> None:
            """Check each reviewer projection against the same material contract."""
            template = probe_template(actual, reviewer_container(image)["probes"])
            require(subset(template["containers"], [reviewer_container(image)])
                    and subset(template["scale"], reviewer_scale())
                    and template["terminationGracePeriodSeconds"] == 15
                    and not template.get("initContainers") and not template.get("volumes")
                    and not template.get("serviceBinds"),
                    "Reviewer compute/probes/scaling/image differs.")
            for item in template["containers"]:
                require(not any(item.get(key) for key in
                                ("env", "command", "args", "volumeMounts")),
                        "Reviewer runtime overrides are forbidden.")

        validate_template(props["template"])
        revision = props["latestRevisionName"]
        require(re.fullmatch(re.escape(n["reviewer"]) + r"--[a-z0-9-]{1,64}", revision)
                is not None and props["latestReadyRevisionName"] == revision,
                "Reviewer latest revision is not the ready revision.")
        revisions = state["reviewer_revisions"]
        active = [r for r in revisions if r["properties"]["active"]]
        require(len(active) == 1 and active[0]["name"] == revision
                and active[0]["properties"]["healthState"] == "Healthy"
                and active[0]["properties"]["runningState"]
                in LEGITIMATE_REVIEWER_RUNNING_STATES
                and active[0]["properties"]["trafficWeight"] == 100
                and active[0]["properties"]["provisioningState"] == "Provisioned",
                "Reviewer active revision is unhealthy, idle, ambiguous or differs "
                "from the reviewer template.")
        validate_template(active[0]["properties"]["template"])
        fqdn = settings["ingress"]["fqdn"]
        require(isinstance(fqdn, str) and re.fullmatch(
            re.escape(n["reviewer"]) + r"\.[a-z0-9-]+\.southcentralus\.azurecontainerapps\.io",
            fqdn) is not None, "Unexpected reviewer hostname; hosted console blocked.")
        return fqdn
    except (KeyError, TypeError, AttributeError) as exc:
        raise VerificationError(
            "Incomplete reviewer observation; inspect CLI/API compatibility.") from exc


def cloud_evidence(config: AzureConfig, digest: str, revision: str) -> dict:
    """Construct only minimized metadata after the trusted collector verifies every gate."""
    return {"schema_version": 1, "classification": "AZURE CLOUD / DETERMINISTIC INFERENCE",
            "verified_at": datetime.now(UTC).isoformat(), "deployment_authorized": False,
            "region": REGION, "image": config.image(digest), "revision": revision,
            "checks": {name: "passed" for name in (
                "inventory", "configuration", "registry_digest", "revision_health", "https_health",
                "deterministic_inference", "bounded_rejection", "azure_monitor_receipt")},
            "replicas": {"minimum": 0, "maximum": 2},
            "limits": ["point-in-time acceptance; no SLA or load-test claim",
                       "no live AI provider; queue/cache remain process-local",
                       "operator must separately establish tested-artifact provenance",
                       "C-026/C-027 final acceptance deferred"],
            "teardown": "human-controlled deletion of the validated dedicated resource group"}
