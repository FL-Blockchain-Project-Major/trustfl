import pathlib

import yaml


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False):
    seen = set()
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            continue
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ValueError(f"Duplicate YAML key: {key!r}")
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


def test_workflows_and_compose_have_no_duplicate_yaml_keys():
    files = list(pathlib.Path(".github/workflows").glob("*.yml")) + list(
        pathlib.Path(".").glob("docker-compose*.yml")
    )
    assert len(files) > 0
    for path in files:
        yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
