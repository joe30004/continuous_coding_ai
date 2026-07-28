# Phase 4：owned paths 与 resource hints 精细化

## 目标

避免所有 package 都声明同一批粗粒度路径，导致 conflict warning 泛滥和资源锁过保守。

## Metadata 先行

第一版先不强改 dataclass 字段，在 `WorkPackageDraft.metadata` 中写：

```json
{
  "ownedPaths": [],
  "readOnlyPaths": [],
  "integrationOnlyPaths": [],
  "mustNotModify": [],
  "parallelizable": true,
  "parallelizationRationale": "Consumes frozen contract and owns disjoint files."
}
```

后续可提升为正式字段：

```python
owned_paths: list[str] = field(default_factory=list)
read_only_paths: list[str] = field(default_factory=list)
integration_only_paths: list[str] = field(default_factory=list)
must_not_modify: list[str] = field(default_factory=list)
parallelizable: bool = True
parallelization_rationale: str | None = None
```

## Ownership 推断

新增：

```python
def infer_package_ownership(package: WorkPackageDraft) -> WorkPackageDraft:
    ...
```

规则：

1. exact file 优先进入 `ownedPaths`。
2. broad glob 不默认成为所有 package 的 owned path。
3. `App.*`、routes、entrypoint 默认由 integration / route package 拥有。
4. 其他 implementation package 将 entrypoint 放入 `readOnlyPaths` 或 `integrationOnlyPaths`。
5. manifest / lockfile 默认进入 `mustNotModify`，除非 package 明确是 dependency/config package。

## Resource lock hints

`resource_lock_hints` 应基于 `ownedPaths`，而不是全部 `affectedPaths`。

```python
resource_lock_hints = resource_locks_from_owned_paths(
    owned_paths,
    required_capabilities,
)
```

## Conflict 规则调整

修改 `_conflict_for_pair()`：

```python
left_owned = _owned_paths(left)
right_owned = _owned_paths(right)

exact_overlap = _path_overlap(left_owned, right_owned)
if exact_overlap:
    return blocking

contract_overlap = _path_overlap(_contract_paths(left), _contract_paths(right))
if contract_overlap:
    return blocking

broad_overlap = _path_overlap(left.affected_paths, right.affected_paths)
if broad_overlap:
    return warning
```

原则：

```text
ownedPaths overlap -> blocking
contract/API/DB overlap -> blocking
affectedPaths broad overlap -> warning
readOnlyPaths overlap -> no conflict
```

## Tests

1. 不同 exact owned files 不冲突。
2. 同 exact owned file blocking。
3. broad affected path overlap warning。
4. readOnly contract path overlap 不冲突。
5. manifest/lockfile 默认 blocking。

## 验收标准

- 不同 exact owned files 的 implementation packages 可同 wave。
- 同 exact owned file 的 packages 不会被同 wave packing。
- entrypoint/routes 这类共享文件默认集中到 integration 或 route package。
- resource lock hints 不再因 broad affected paths 过度串行化。
