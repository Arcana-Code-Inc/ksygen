// A save-game header in the style of an Unreal Engine 5 project. It parses with --preset ue5
// and without the engine's headers.
#pragma once

#include "CoreMinimal.h"
#include "PlayerSave.generated.h"

UENUM(BlueprintType)
enum class EItemKind : uint8
{
    None UMETA(DisplayName = "None"),
    Weapon,
    Armor
};

USTRUCT(BlueprintType)
struct FInventoryItem
{
    GENERATED_BODY()

    UPROPERTY(SaveGame)
    FGuid Id;

    UPROPERTY(SaveGame)
    EItemKind Kind = EItemKind::None;

    UPROPERTY(SaveGame)
    int32 Count = 0;

    UPROPERTY(SaveGame)
    FName Tag;
};

USTRUCT(BlueprintType)
struct SAVEDEMO_API FPlayerSave
{
    GENERATED_USTRUCT_BODY()

    UPROPERTY(SaveGame) FVector Location;
    UPROPERTY(SaveGame) FRotator Rotation;
    UPROPERTY(SaveGame) FQuat Facing;
    UPROPERTY(SaveGame) FTransform Spawn;
    UPROPERTY(SaveGame) FVector2D Cursor;
    UPROPERTY(SaveGame) FVector4 Tint;
    UPROPERTY(SaveGame) FVector3d Exact;
    UPROPERTY(SaveGame) FVector3f Offset;
    UPROPERTY(SaveGame) FVector2f Uv;
    UPROPERTY(SaveGame) FVector4f Weights;
    UPROPERTY(SaveGame) FRotator3f Lean;
    UPROPERTY(SaveGame) FQuat4f Spin;
    UPROPERTY(SaveGame) FTransform3f Bone;
    UPROPERTY(SaveGame) FIntPoint Cell;
    UPROPERTY(SaveGame) FIntVector Chunk;
    UPROPERTY(SaveGame) FColor Badge;
    UPROPERTY(SaveGame) FLinearColor Glow;
    UPROPERTY(SaveGame) FString DisplayName;
    UPROPERTY(SaveGame) FName Region;
    UPROPERTY(SaveGame) FInventoryItem Equipped;
    UPROPERTY(SaveGame) TArray<FInventoryItem> Items;
    UPROPERTY(SaveGame) TMap<FName, int32> Counters;
    UPROPERTY(SaveGame) TSet<FGuid> Seen;
    TStaticArray<uint16, 4> Hotbar;
    UPROPERTY(SaveGame) int64 PlayTicks = 0;
    UPROPERTY(SaveGame) uint64 Seed = 0;
    UPROPERTY(SaveGame) int8 Mood = 0;
    UPROPERTY(SaveGame) int16 Level = 1;
    UPROPERTY(SaveGame) uint32 Coins = 0;
    UPROPERTY(SaveGame) uint8 Flags = 0;
    UPROPERTY(SaveGame) FInventoryItem Loadout[3];
    UPROPERTY(SaveGame) FGuid Visited[2];
};
