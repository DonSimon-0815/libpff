from ctypes import ArgumentError
import re
from pathlib import Path
from typing import List
from jinja2 import Environment, FileSystemLoader


# Configuration
HEADER_DIR = "../libpff"
OUTPUT_DIR = "LibPff/Interop"
NAMESPACE = "LibPff.Interop"

# Regex for function declarations
FUNC_REGEX = re.compile(
    r'LIBPFF_EXTERN\s*\\?\s*([a-zA-Z0-9_]+)\s+([a-zA-Z0-9_]+)\s*\(([^)]*)\)\s*;',
    re.MULTILINE | re.DOTALL
)

# Regex for normalization
NORMALIZE_WHITESPACE = re.compile(r'\s+')

CS_KEYWORDS = {
    "string", "int", "long", "uint", "byte", "sbyte", "short", "ushort",
    "char", "object", "decimal", "double", "float", "bool", "nint", "nuint",
    "void"
}

# Type mapping dictionaries
TYPE_MAPPINGS = {
    "out_parameters": {
        ("int", 1): "out int",
        ("size64_t", 1): "out long",
        ("off64_t", 1): "out long",
        ("ssize_t", 1): "out long",
        ("size_t", 1): "out UIntPtr",
        ("uint32_t", 1): "out uint",
        ("uint8_t", 1): "out byte",
        ("uint16_t", 1): "out ushort",
        ("uint64_t", 1): "out ulong",
        ("double", 1): "out double",
    },
    "buffers": {
        ("uint8_t", "buffer"): "byte[]",
        ("uint8_t", "string"): "byte[]",
        ("uint8_t", "data"): "byte[]",
        ("uint8_t", "utf8_string"): "byte[]",
        ("uint8_t", "utf8_entry_name"): "byte[]",
        ("uint8_t", "utf8_sub_folder_name"): "byte[]",
        ("uint8_t", "utf8_sub_message_name"): "byte[]",
        ("uint8_t", "message_body"): "byte[]",
        ("uint8_t", "binary_data"): "byte[]",
        ("uint8_t", "value_data"): "byte[]",
        ("uint8_t", "guid"): "byte[]",
        ("uint8_t", "gui_data"): "byte[]",
        ("uint16_t",): "ushort[]",
        ("uint16_t", "utf16_string"): "ushort[]",
        ("uint16_t", "utf16_entry_name"): "ushort[]",
        ("uint16_t", "utf16_sub_folder_name"): "ushort[]",
        ("uint16_t", "utf16_sub_message_name"): "ushort[]",
    },
    "strings": {
        ("char", 1): "[MarshalAs(UnmanagedType.LPStr)] string",
        ("wchar_t", 1): "[MarshalAs(UnmanagedType.LPWStr)] string",
    },
    "scalars": {
        ("int", 0): "int",
        ("uint32_t", 0): "uint",
        ("uint64_t", 0): "ulong",
        ("size_t", 0): "UIntPtr",
        ("ssize_t", 0): "long",
        ("off64_t", 0): "long",
        ("size64_t", 0): "long",
        ("uint8_t", 0): "byte",
        ("uint16_t", 0): "ushort",
        ("double", 0): "double",
    },
}

RETURN_TYPE_MAPPING = {
    "void": "void",
    "int": "int",
    "ssize_t": "long",
    "off64_t": "long",
    "size64_t": "long",
    "size_t": "UIntPtr",
}

# Model

class CParameter:
    def __init__(self, c_type: str, name: str, index: int):
        self.c_type = self._normalize_type(c_type)
        self.name_original = name
        self.index = index
        self.pointer_level = self.c_type.count("*")
        self.base_type = self.c_type.replace("*", "").strip()
        self.name = self._sanitize_name(name, index)

    @staticmethod
    def _normalize_type(c_type: str) -> str:
        c_type = NORMALIZE_WHITESPACE.sub(" ", c_type).strip()
        return c_type.replace("const ", "").replace("\n", "").strip()

    def _sanitize_name(self, name: str, index: int) -> str:
        n = name.strip()
        if not n:
            return f"arg_{index}"
        if n in CS_KEYWORDS:
            return f"{n}_{index}"
        if n and n[0] in "*&":
            return f"{n[1:]}_{index}" if len(n) > 1 else f"arg_{index}"
        return n

    def __str__(self):
        return f"{self.c_type} {self.name}"

    @property
    def cs_type(self) -> str:
        bt = self.base_type
        lvl = self.pointer_level
        pname = self.name.lower()

        if "libcerror_error_t" in self.c_type and lvl >= 2:
            return "out IntPtr"
        if "libcerror_error_t" in self.c_type and lvl == 1:
            return "IntPtr"

        if bt == "char" and pname in ("string", "string_2", "buffer"):
            return "StringBuilder"

        if bt == "uint8_t" and lvl == 1 and pname in (
            "buffer", "string", "data", "utf8_string", "binary_data",
            "value_data", "guid", "utf8_entry_name", "utf8_sub_folder_name",
            "utf8_sub_message_name", "message_body", "gui_data"
        ):
            return "byte[]"

        if bt == "uint16_t" and lvl == 1 and pname in (
            "utf16_string", "utf16_entry_name", "utf16_sub_folder_name",
            "utf16_sub_message_name"
        ):
            return "ushort[]"

        key = (bt, lvl)
        if key in TYPE_MAPPINGS["out_parameters"]:
            return TYPE_MAPPINGS["out_parameters"][key]

        if (bt, lvl) in TYPE_MAPPINGS["strings"]:
            return TYPE_MAPPINGS["strings"][(bt, lvl)]

        if (bt, lvl) in TYPE_MAPPINGS["scalars"]:
            return TYPE_MAPPINGS["scalars"][(bt, lvl)]

        if lvl >= 2:
            return "out IntPtr"
        if lvl == 1:
            return "IntPtr"

        return "IntPtr"

    @property
    def cs_signature(self) -> str:
        return f"{self.cs_type} {self.name}"

    @property
    def cs_call_arg(self) -> str:
        if self.cs_type.startswith("out "):
            return f"out {self.name}"
        return self.name


class CFunctionSignature:
    def __init__(self, return_type: str, name: str, params: List[CParameter]):
        self.return_type = self._normalize_type(return_type)
        self.name = name
        self.params = params
        self.cs_return_type = map_return_type(self.return_type)

    @staticmethod
    def _normalize_type(c_type: str) -> str:
        c_type = NORMALIZE_WHITESPACE.sub(" ", c_type).strip()
        return c_type.replace("const ", "").replace("\n", "").strip()

    def __str__(self):
        params_str = ", ".join(str(p) for p in self.params)
        return f"{self.return_type} {self.name}({params_str});"

# Jinja environment

jinja_env = Environment(
    loader=FileSystemLoader("code-templates"),
    trim_blocks=True,
    lstrip_blocks=True,
)

# Parsing

def _parse_parameters(param_str: str) -> List[CParameter]:
    if not param_str or param_str.strip() == "void":
        return []

    params: List[CParameter] = []
    raw = [p.strip() for p in param_str.split(",") if p.strip()]

    for index, p in enumerate(raw, 1):
        tokens = NORMALIZE_WHITESPACE.sub(" ", p).split()
        if not tokens:
            continue

        param_name_token = tokens[-1]
        type_tokens = tokens[:-1]

        stars = ""
        while param_name_token.startswith("*"):
            stars += "*"
            param_name_token = param_name_token[1:]

        c_type = (" ".join(type_tokens) + stars).strip()
        param_name = param_name_token.strip()
        params.append(CParameter(c_type, param_name, index))

    return params


def extract_functions(header_dir: str) -> List[CFunctionSignature]:
    functions: List[CFunctionSignature] = []
    header_path = Path(header_dir)

    for header_file in header_path.rglob("*.h"):
        with open(header_file, "r", encoding="utf-8", errors="ignore") as fh:
            content = fh.read()
        for return_type, func_name, params_str in FUNC_REGEX.findall(content):
            params = _parse_parameters(params_str)
            functions.append(CFunctionSignature(return_type, func_name, params))

    return functions

def map_return_type(ret: str) -> str:
    r = ret.replace("\n", " ").strip().replace("const ", "").strip()
    return RETURN_TYPE_MAPPING.get(r, "int")

def c_to_cs_name(c_name: str) -> str:
    s = c_name
    if s.startswith("libpff_"):
        s = s[len("libpff_"):]
    parts = [p for p in s.split("_") if p]
    cs = "".join(part.capitalize() for part in parts)
    if cs and cs[0].isdigit():
        cs = "_" + cs
    if cs.lower() in CS_KEYWORDS:
        cs = cs + "_"
    return cs

# Code generator

def write_c_signatures(
    output_dir: Path,
    functions: List[CFunctionSignature],
    file_name: Path
) -> None:
    template = jinja_env.get_template("c_signatures.txt.j2")

    fn_models = []
    for fn in functions:
        fn_models.append({
            "signature": str(fn)
        })

    output = template.render(
        functions=fn_models,
    )

    output_file = output_dir / file_name
    output_file.write_text(output, encoding="utf-8")

def write_adapter_interface(
    output_dir: Path,
    namespace: str,
    classname: str,
    functions: List[CFunctionSignature]
) -> None:
    template = jinja_env.get_template("adapter_interface.cs.j2")

    fn_models = []
    for fn in functions:
        fn_models.append({
            "return_type": fn.cs_return_type,
            "cs_name": c_to_cs_name(fn.name),
            "params_str": ", ".join(p.cs_signature for p in fn.params),
        })

    output = template.render(
        namespace=namespace,
        classname=classname,
        functions=fn_models,
    )

    output_file = output_dir / f"{classname}.cs"
    output_file.write_text(output, encoding="utf-8")

def write_native_class(
    output_dir: Path,
    namespace: str,
    classname: str,
    functions: List[CFunctionSignature]
) -> None:
    template = jinja_env.get_template("native_class.cs.j2")

    fn_models = []
    for fn in functions:
        return_type = fn.cs_return_type
        if fn.return_type in ("ssize_t", "off64_t", "size64_t"):
            return_type = "long"

        fn_models.append({
            "entrypoint": fn.name,
            "cs_name": c_to_cs_name(fn.name),
            "return_type": return_type,
            "params_str": ", ".join(p.cs_signature for p in fn.params),
        })

    output = template.render(
        namespace=namespace,
        classname=classname,
        dll_name="libpff.dll",
        functions=fn_models,
        charset="CharSet = CharSet.Unicode",
    )

    output_file = output_dir / f"{classname}.cs"
    output_file.write_text(output, encoding="utf-8")


def write_adapter_class(
    output_dir: Path,
    namespace: str,
    classname: str,
    native_classname: str,
    functions: List[CFunctionSignature]
) -> None:
    template = jinja_env.get_template("adapter_class.cs.j2")

    fn_models = []
    for fn in functions:
        fn_models.append({
            "cs_name": c_to_cs_name(fn.name),
            "cs_return_type": fn.cs_return_type,
            "params_str": ", ".join(p.cs_signature for p in fn.params),
            "call_args": ", ".join(p.cs_call_arg for p in fn.params),
        })

    output = template.render(
        namespace=namespace,
        classname=classname,
        native_classname=native_classname,
        functions=fn_models,
    )

    output_file = output_dir / f"{classname}.cs"
    output_file.write_text(output, encoding="utf-8")


def write_safe_handle(
    output_dir: Path,
    namespace: str,
    classname: str,
    function: CFunctionSignature
) -> None:
    template = jinja_env.get_template("safe_handle.cs.j2")

    adapter_cleanup_function = c_to_cs_name(function.name)

    if len(function.params) == 1:
        adapter_call = f"{adapter_cleanup_function}(out handle)"
    elif len(function.params) == 2:
        adapter_call = f"{adapter_cleanup_function}(out tmp, out error)"
    else:
        raise ArgumentError("SafeHandle generator failed")

    output = template.render(
        namespace=namespace,
        classname=classname,
        return_type=function.return_type,
        adapter_call=adapter_call,
    )

    output_file = output_dir / f"{classname}.cs"
    output_file.write_text(output, encoding="utf-8")

# Main

def main() -> None:
    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)

    functions = extract_functions(HEADER_DIR)
    if not functions:
        print("Warning: No functions found.")
        return

    write_c_signatures(Path(OUTPUT_DIR), functions, "libpff-capi.txt")
    write_adapter_interface(Path(OUTPUT_DIR), NAMESPACE, "INativeAdapter", functions)
    write_native_class(Path(OUTPUT_DIR), NAMESPACE, "Native", functions)
    write_adapter_class(Path(OUTPUT_DIR), NAMESPACE, "NativeAdapter", "Native", functions)

    cleanup_functions = [obj for obj in functions if obj.name.lower().endswith("free")]
    for function in cleanup_functions:
        classname = c_to_cs_name(function.name)
        classname = re.sub("Free$", "Handle", classname)
        write_safe_handle(Path(OUTPUT_DIR), NAMESPACE, classname, function)

    print(f"Extracted {len(functions)} functions.")
    print(f"Output files written to '{OUTPUT_DIR}'")


if __name__ == "__main__":
    main()
