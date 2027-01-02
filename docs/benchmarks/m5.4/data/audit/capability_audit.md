# M5.4 Real-World Capability Gap Audit (8 Unmodified Pinned Repos)

Non-test `.py` files audited: **66** | `top_static_eligible`: **2** (**3.03%**)
Live `kive-mcp` probes: **17** (`find_source` source=7, ambiguous=1, other=9; `inspect_fact` verified=0, unknown=17)

| Rank | Category | Repos | Files (%) | Occurrences | Complexity | Correctness Risk |
|---:|---|---:|---:|---:|---|---|
| 1 | `strings_and_booleans` | 8/8 | 64 (97.0%) | 5323 | Low-Medium | Low-Medium (bool subclasses int in Python; string escape/concat semantics) |
| 2 | `unsupported_expressions` | 8/8 | 62 (93.9%) | 9595 | Medium-High | High (calls, attribute access, division/bitwise/unary/f-strings, ternary) |
| 3 | `dependency_resolution` | 8/8 | 56 (84.8%) | 286 | Medium-High | High (plain imports, multi-name/wildcard imports, stdlib/external deps) |
| 4 | `collections` | 8/8 | 55 (83.3%) | 1875 | Medium-High | High (mutability, aliasing, comprehensions, runtime construction) |
| 5 | `functions_and_classes` | 8/8 | 54 (81.8%) | 597 | High | Very High (control flow, side effects, dynamic dispatch, metaclasses) |
| 6 | `source_discovery_and_semantics` | 8/8 | 42 (63.6%) | 115 | Medium | Medium-High (docstrings, control flow `if/try/with`, size/module caps, non-ASCII) |
| 7 | `nested_directories_packages` | 7/8 | 61 (92.4%) | 61 | Medium | High (shadowing, __init__.py re-exports, sys.path ambiguity) |
| 8 | `type_annotations` | 7/8 | 52 (78.8%) | 2899 | Low-Medium | Medium (TYPE_CHECKING blocks, forward refs, postponed annotations) |
| 9 | `relative_imports` | 6/8 | 42 (63.6%) | 280 | Medium | High (package context and __package__ resolution) |
| 10 | `hex_oct_bin_literals` | 2/8 | 3 (4.5%) | 3 | Low | Low (deterministic base-2/8/16 integer parsing with i64 bounds) |

## Live `kive-mcp` Probes on Unmodified Snapshots

| Repo | Subdir | `find` | `find_status` (excerpts) | `fact` | `fact_status` | Reason |
|---|---|---|---|---|---|---|
| `bottle` | `.` | `Bottle` | `unknown` (0) | `bottle.MAX_PARAMS` | `unknown` | `missing or excluded module: bottle` |
| `bottle` | `.` | `route` | `unknown` (0) | `bottle.DEBUG` | `unknown` | `missing or excluded module: bottle` |
| `six` | `.` | `PY3` | `unknown` (0) | `six.PY3` | `unknown` | `missing or excluded module: six` |
| `six` | `.` | `add_metaclass` | `ambiguous` (0) | `six.MAXSIZE` | `unknown` | `missing or excluded module: six` |
| `iniconfig` | `.` | `IniConfig` | `unknown` (0) | `iniconfig.IniConfig` | `unknown` | `missing or excluded module: iniconfig` |
| `iniconfig` | `src/iniconfig` | `parse_lines` | `source` (3) | `_parse.COMMENTCHARS` | `unknown` | `unsupported or dynamic statement in _parse.py` |
| `tomli` | `.` | `loads` | `unknown` (0) | `tomli.loads` | `unknown` | `missing or excluded module: tomli` |
| `tomli` | `src/tomli` | `parse_basic_str` | `source` (2) | `_parser.ASCII_CTRL` | `unknown` | `unsupported or dynamic statement in _parser.py` |
| `itsdangerous` | `.` | `Signer` | `unknown` (0) | `itsdangerous.Signer` | `unknown` | `missing or excluded module: itsdangerous` |
| `itsdangerous` | `src/itsdangerous` | `Signer` | `source` (1) | `signer.Signer` | `unknown` | `missing or excluded module: signer` |
| `python-dotenv` | `.` | `load_dotenv` | `unknown` (0) | `dotenv.load_dotenv` | `unknown` | `missing or excluded module: dotenv` |
| `python-dotenv` | `src/dotenv` | `__version__` | `source` (1) | `version.__version__` | `unknown` | `unsupported integer expression` |
| `requests` | `.` | `__build__` | `unknown` (0) | `requests.__version__.__build__` | `unknown` | `missing or excluded module: requests` |
| `requests` | `src/requests` | `__build__` | `source` (1) | `__version__.__build__` | `unknown` | `expected a decimal integer` |
| `requests` | `src/requests` | `PreparedRequest` | `source` (1) | `models.PreparedRequest` | `unknown` | `unsupported or dynamic statement in models.py` |
| `click` | `.` | `Command` | `unknown` (0) | `click.Command` | `unknown` | `missing or excluded module: click` |
| `click` | `src/click` | `echo` | `source` (1) | `_compat.CYGWIN` | `unknown` | `unsupported or dynamic statement in _compat.py` |
