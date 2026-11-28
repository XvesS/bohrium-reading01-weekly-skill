"""Inspect the supplied contract before processing; validate without remote refs."""
import copy
import json
import re
from pathlib import Path


def field_types(value):
    def kind(item):
        return ('null' if item is None else 'boolean' if isinstance(item, bool)
                else 'object' if isinstance(item, dict) else 'array' if isinstance(item, list)
                else 'string' if isinstance(item, str) else 'number')
    return {k: kind(v) for k, v in value.items()} if isinstance(value, dict) else {'$': kind(value)}


def contract_schema(contract):
    """Accept JSON Schema or explicitly declared field lists; never infer answers."""
    if not contract:
        return {'type': 'object'}, ['output_contract was not supplied']
    if isinstance(contract, dict):
        for key in ('json_schema', 'result_schema', 'schema', 'result.json'):
            if isinstance(contract.get(key), dict):
                return contract_schema(contract[key])
        if set(contract) & {'properties', 'type', '$schema', '$ref', '$defs', 'required', 'allOf', 'anyOf', 'oneOf'}:
            return copy.deepcopy(contract), []
        fields = contract.get('fields', contract.get('required_fields'))
        if fields is None:
            fields = {k: v for k, v in contract.items() if k not in ('description', 'notes', 'required_files')}
    else:
        fields = contract
    if isinstance(fields, list):
        props = {}
        required = []
        for field in fields:
            if isinstance(field, str):
                props[field] = {}; required.append(field)
            elif isinstance(field, dict) and (field.get('name') or field.get('field')):
                name = field.get('name', field.get('field'))
                props[name] = {k: v for k, v in field.items() if k not in ('name', 'field', 'required')}
                if field.get('required', True): required.append(name)
        return {'type': 'object', 'properties': props, 'required': required}, []
    if isinstance(fields, dict):
        props = {}
        for key, value in fields.items():
            if isinstance(value, dict):
                props[key] = copy.deepcopy(value)
            elif value in ('string', 'array', 'object', 'integer', 'number', 'boolean', 'null'):
                props[key] = {'type': value}
            else:
                props[key] = {'description': str(value)}
        return {'type': 'object', 'properties': props, 'required': list(props)}, []
    return {'type': 'object'}, ['Unrecognized output_contract; needs manual contract mapping']


def validate(value, schema):
    """Local schema validation. Unsupported external references are an error."""
    def external(node):
        if isinstance(node, dict):
            if '$ref' in node and (not isinstance(node['$ref'], str) or not node['$ref'].startswith('#')): return True
            return any(external(v) for v in node.values())
        if isinstance(node, list): return any(external(v) for v in node)
        return False
    if external(schema): return ['External schema references are unsupported offline']
    try:
        import jsonschema
        cls = jsonschema.validators.validator_for(schema)
        cls.check_schema(schema)
        return [f"{'.'.join(map(str, e.absolute_path)) or '$'}: {e.message}"
                for e in sorted(cls(schema).iter_errors(value), key=lambda x: str(list(x.path)))]
    except ImportError:
        return _basic_validate(value, schema, schema)
    except Exception as exc:
        return [f'Schema validation failed: {type(exc).__name__}: {exc}']


def _basic_validate(value, schema, root, path='$'):
    if schema is True: return []
    if schema is False: return [path + ': schema rejects value']
    if '$ref' in schema:
        target = root
        for part in schema['$ref'][2:].split('/'):
            target = target[part.replace('~1', '/').replace('~0', '~')]
        return _basic_validate(value, target, root, path)
    errors = []
    supported = {'type', 'properties', 'required', 'items', 'enum', 'const', 'additionalProperties',
                 'minItems', 'maxItems', 'minLength', 'maxLength', 'minimum', 'maximum', 'pattern',
                 'allOf', 'anyOf', 'oneOf', '$ref', '$defs', 'definitions', 'description', 'title',
                 '$schema', '$id', 'default', 'examples', 'format'}
    unknown = set(schema) - supported
    if unknown: errors.append(f'{path}: install-free fallback cannot validate {sorted(unknown)}')
    kind = schema.get('type')
    kinds = kind if isinstance(kind, list) else [kind]
    checks = {'object': lambda: isinstance(value, dict), 'array': lambda: isinstance(value, list),
              'string': lambda: isinstance(value, str), 'boolean': lambda: isinstance(value, bool),
              'null': lambda: value is None, 'integer': lambda: type(value) is int,
              'number': lambda: type(value) in (int, float)}
    if kind and not any(checks.get(t, lambda: False)() for t in kinds):
        return [f'{path}: expected {kind}']
    if 'enum' in schema and value not in schema['enum']: errors.append(path + ': not in enum')
    if 'const' in schema and value != schema['const']: errors.append(path + ': wrong const')
    if isinstance(value, dict):
        for key in schema.get('required', []):
            if key not in value: errors.append(f'{path}.{key}: missing')
        props = schema.get('properties', {})
        for key, item in value.items():
            if key in props: errors.extend(_basic_validate(item, props[key], root, path + '.' + key))
            elif schema.get('additionalProperties') is False: errors.append(path + '.' + key + ': extra field')
            elif isinstance(schema.get('additionalProperties'), dict):
                errors.extend(_basic_validate(item, schema['additionalProperties'], root, path + '.' + key))
    if isinstance(value, list):
        for i, item in enumerate(value): errors.extend(_basic_validate(item, schema.get('items', {}), root, f'{path}[{i}]'))
        if len(value) < schema.get('minItems', 0): errors.append(path + ': too few items')
        if len(value) > schema.get('maxItems', float('inf')): errors.append(path + ': too many items')
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0): errors.append(path + ': string too short')
        if len(value) > schema.get('maxLength', float('inf')): errors.append(path + ': string too long')
        if 'pattern' in schema and not re.search(schema['pattern'], value): errors.append(path + ': pattern mismatch')
    if type(value) in (int, float):
        if value < schema.get('minimum', -float('inf')) or value > schema.get('maximum', float('inf')): errors.append(path + ': outside range')
    for sub in schema.get('allOf', []): errors.extend(_basic_validate(value, sub, root, path))
    for op in ('anyOf', 'oneOf'):
        if op in schema:
            n = sum(not _basic_validate(value, sub, root, path) for sub in schema[op])
            if not n or (op == 'oneOf' and n != 1): errors.append(path + ': ' + op + ' failed')
    return errors


def field_schema(schema, root=None, visited=None):
    """Resolve local object fields for mapping without weakening the validation schema."""
    root = schema if root is None else root
    visited = set() if visited is None else visited
    if not isinstance(schema, dict): return {}
    merged = copy.deepcopy(schema)
    ref = schema.get('$ref')
    if isinstance(ref, str) and ref.startswith('#/') and ref not in visited:
        target = root
        try:
            for part in ref[2:].split('/'):
                target = target[part.replace('~1', '/').replace('~0', '~')]
            resolved = field_schema(target, root, visited | {ref})
            merged = {**resolved, **{k:v for k,v in merged.items() if k != '$ref'}}
            merged['properties'] = {**resolved.get('properties', {}), **schema.get('properties', {})}
            merged['required'] = list(dict.fromkeys(resolved.get('required', []) + schema.get('required', [])))
        except (KeyError, TypeError): pass  # Full validator reports the bad reference.
    for sub in schema.get('allOf', []):
        resolved = field_schema(sub, root, visited)
        merged['properties'] = {**merged.get('properties', {}), **resolved.get('properties', {})}
        merged['required'] = list(dict.fromkeys(merged.get('required', []) + resolved.get('required', [])))
    return merged


def canonical_payload(result, schema):
    """Map only established content names. Unknown fields remain explicitly unresolved."""
    aliases = {'paragraphs': 'blocks', 'content_blocks': 'blocks', 'formulas': 'equations',
               'sources': 'evidence', 'source_evidence': 'evidence', 'full_text': 'text',
               'document_text': 'text', 'document_metadata': 'metadata', 'quality_checks': 'quality',
               'figures_and_captions': 'figures', 'changes': 'change_records',
               'document_structure': 'sections', 'reading_order': 'reading_order'}
    schema = field_schema(schema)
    unknown = []
    for field, spec in schema.get('properties', {}).items():
        if field in result: continue
        canonical = aliases.get(field)
        if canonical in result:
            result[field] = copy.deepcopy(result[canonical])
        else:
            # A null is a visible unfulfilled field, not an invented answer of the right type.
            result[field] = None
            unknown.append(field)
    for field in schema.get('required', []):
        if field not in result: result[field] = None; unknown.append(field)
    if unknown:
        result['uncertainty'].append({'kind': 'unresolved_contract', 'fields': unknown,
                                      'reason': 'Requires evidence-grounded field mapping; see contract.json'})
    return unknown


def write_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)

