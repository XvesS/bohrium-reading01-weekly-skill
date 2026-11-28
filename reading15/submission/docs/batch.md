# Executable batch and query interface

Input and examples below are schematic; replace all source IDs, text and paragraph IDs with supplied evidence. A full synthetic runnable example is `examples/demo.py`.

```json
{
  "source_id":"SOURCE_FROM_SOURCES_JSON",
  "nodes":[
    {"key":"method-class","surface":"EXACT METHOD WORDS","type":"Method","layer":"concept","attribution":"self","anchor":{"source_id":"SOURCE_FROM_SOURCES_JSON","paragraph_id":"ACTUAL_ID","quote":"EXACT QUOTE CONTAINING SURFACE"}},
    {"key":"method-use","surface":"EXACT METHOD WORDS","type":"Method","layer":"instance","attribution":"self","anchor":{"source_id":"SOURCE_FROM_SOURCES_JSON","paragraph_id":"ACTUAL_ID","quote":"EXACT QUOTE CONTAINING SURFACE"}}
  ],
  "edges":[
    {"key":"type-of-method","subject":"method-use","relation":"instance_of","object":"method-class","direction":"subject_to_object","qualifiers":{"conditions":"not_reported"},"evidence_strength":"direct","attribution":"self","claim_text":"Faithful statement of this particular method use","anchor":{"source_id":"SOURCE_FROM_SOURCES_JSON","paragraph_id":"ACTUAL_ID","quote":"EXACT QUOTE ESTABLISHING USE"}}
  ],
  "alignments":[],"conflicts":[],"reviewed_paragraphs":["ACTUAL_ID"],"uncertainty":[]
}
```

`key` is local within one source; `node_id = n_ + first20(sha256([source_id,key]))`, with JSON serialization fixed in code. `edge_id` uses the same scheme and prefix `e_`. Replaying the identical batch is a no-op. Never reuse a key for a different sense or object; accepted IDs are immutable. References within a batch may be local node keys; previous nodes use full IDs returned by the earlier apply command. A repeated key in a modified batch is rejected rather than silently changing old facts. Additional mentions can use new keys and explicit alignment.

Concept aliases must each have an exact surface and anchor. Nodes may have `anchors`, an additional list of evidence anchors. `definition` is mandatory for merging metrics. Optional external vocabulary mapping is `{ "normalized_to": {"value":"external name", "external":true} }`, not a node name.

Each alignment has `candidate_a`, `candidate_b`, `decision`, `basis`, `evidence` (at least one exact anchor for each original candidate). A merge adds `criterion` (`exact_identity` or `explicit_alias`) and `identity_explanation` explaining checked meaning/conditions. An unresolved decision adds `needed_evidence`. Keep-separate can use `conflict_kind` such as `different_samples`, `metric_definition`, `homonym` or `condition_incompatible`. The saved decision adds immutable `candidate_snapshots` and a `survivor_id` for a merge. Different physical samples must stay separate even when the supplied corpus discusses an external common sample; identity links are not merges.

`conflicts` objects: `kind`, `node_ids`, `status`, `reason`, `evidence` anchors. `kind: conclusion_conflict` requires explicit opposing conclusions and comparable conditions; a difference of experimental conditions belongs under `condition_incompatible`, not a logical contradiction. Cross-paper conflict records can cite multiple source anchors, while each ordinary scientific claim edge stays source-scoped. Unreported qualifiers remain `not_reported`; distinguish unavailable from zero.

Query specs are executable JSON, no SQL engine needed:

```json
{"query_id":"q1","question":"Which methods and conditions occur in each paper?","mode":"compare","types":["Method","Material","Condition","Dataset","Metric"]}
```
```json
{"query_id":"q2","question":"What supports this actual finding?","mode":"trace","target_id":"ACCEPTED_NODE_OR_EDGE_ID"}
```
```json
{"query_id":"q3","question":"Does this method outperform the comparison method under the reported conditions?","mode":"relation","subject":"ACCEPTED_NODE_ID","relation":"outperforms","object":"ANOTHER_ACCEPTED_NODE_ID","qualifiers":{}}
```

Relation query preserves direction and exact qualifier equality when filters are requested. Direct self evidence answers a query; cited, inferred and co-occurrence edges are shown as candidates with missing evidence. It does not run transitive or causal inference. `compare` groups each relation under its supporting source and retains qualifiers, so two values cannot accidentally become one conclusion. A query answers only within the graph's observed coverage.

Do not edit generated query results or logs. Fix extraction/specs and rerun the command. Re-run all queries after graph modifications. `run.log.graph_sha256` hashes canonical nodes/edges; `stdout_sha256` hashes actual worker stdout. Result `subgraph` contains node and edge IDs; the global HTML inspector can search their surfaces.
