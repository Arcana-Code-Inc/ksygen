"""The bundled ue5 preset: its sizes, alignments, and fields are measured facts, so a change to
any of them must be deliberate."""

from __future__ import annotations

from ksygen import datafiles

LAYOUTS = {
    "FVector": (24, 8, ["X", "Y", "Z"], "f8"),
    "FVector3d": (24, 8, ["X", "Y", "Z"], "f8"),
    "FVector2D": (16, 8, ["X", "Y"], "f8"),
    "FVector4": (32, 16, ["X", "Y", "Z", "W"], "f8"),
    "FRotator": (24, 8, ["Pitch", "Yaw", "Roll"], "f8"),
    "FQuat": (32, 16, ["X", "Y", "Z", "W"], "f8"),
    "FVector3f": (12, 4, ["X", "Y", "Z"], "f4"),
    "FVector2f": (8, 4, ["X", "Y"], "f4"),
    "FVector4f": (16, 16, ["X", "Y", "Z", "W"], "f4"),
    "FRotator3f": (12, 4, ["Pitch", "Yaw", "Roll"], "f4"),
    "FQuat4f": (16, 16, ["X", "Y", "Z", "W"], "f4"),
    "FIntPoint": (8, 4, ["X", "Y"], "s4"),
    "FIntVector": (12, 4, ["X", "Y", "Z"], "s4"),
    "FColor": (4, 4, ["B", "G", "R", "A"], "u1"),
    "FLinearColor": (16, 4, ["R", "G", "B", "A"], "f4"),
    "FGuid": (16, 4, ["A", "B", "C", "D"], "u4"),
    "FName": (8, 4, ["ComparisonIndex", "Number"], "u4"),
}
OPAQUE = {
    "FTransform": (96, 16, None),
    "FTransform3f": (48, 16, None),
    "FString": (16, 8, None),
    "TArray": (16, 8, 2),
    "TMap": (80, 8, 4),
    "TSet": (80, 8, 3),
}
PRIMITIVES = {
    "int8": "s1",
    "int16": "s2",
    "int32": "s4",
    "int64": "s8",
    "uint8": "u1",
    "uint16": "u2",
    "uint32": "u4",
    "uint64": "u8",
}


def test_ue5_preset_types() -> None:
    preset = datafiles.load_preset("ue5")
    assert set(preset.types) == {*LAYOUTS, *OPAQUE, *PRIMITIVES, "TStaticArray"}
    for key, (size, align, fields, ksy) in LAYOUTS.items():
        entry = preset.types[key]
        assert (entry.kind, entry.size, entry.align) == ("fields", size, align), key
        assert [f.name for f in entry.fields] == fields, key
        assert {f.ksy for f in entry.fields} == {ksy}, key
    for key, (size, align, params) in OPAQUE.items():
        entry = preset.types[key]
        assert (entry.kind, entry.size, entry.align, entry.template_params) == (
            "opaque",
            size,
            align,
            params,
        ), key
        assert entry.todo, key
    for key, ksy in PRIMITIVES.items():
        assert preset.types[key].ksy == ksy
    array = preset.types["TStaticArray"]
    assert (array.template_params, array.element_param, array.count_param) == (3, 0, 1)
    assert [k for k, e in preset.types.items() if e.key_candidate] == ["FGuid"]
    assert [k for k, e in preset.types.items() if e.warn] == ["FName"]
    assert all(e.declare for e in preset.types.values())


def test_ue5_preset_macros_and_includes() -> None:
    preset = datafiles.load_preset("ue5")
    names = [m.split("(", 1)[0] for m in preset.macros]
    assert names == [
        "UCLASS",
        "USTRUCT",
        "UENUM",
        "UPROPERTY",
        "UFUNCTION",
        "UMETA",
        "GENERATED_BODY",
        "GENERATED_USTRUCT_BODY",
    ]
    assert preset.macro_patterns == ("[A-Z0-9_]+_API",)
    assert preset.stub_includes == ("*.generated.h", "CoreMinimal.h")
