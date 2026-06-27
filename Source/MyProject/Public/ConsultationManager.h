#pragma once

#include "CoreMinimal.h"
#include "UObject/NoExportTypes.h"
#include "Http.h"
#include "ConsultationManager.generated.h"

// -------------------------------------------------------
// 原有结构体：逐条得分（保持不变）
// -------------------------------------------------------
USTRUCT(BlueprintType)
struct FScoreItem
{
    GENERATED_BODY()

    UPROPERTY(BlueprintReadOnly)
    FString Stage;

    UPROPERTY(BlueprintReadOnly)
    FString Desc;

    UPROPERTY(BlueprintReadOnly)
    int32 Score;
};

// -------------------------------------------------------
// 原有结构体：单个阶段汇总报告（保持不变）
// -------------------------------------------------------
USTRUCT(BlueprintType)
struct FStageReport
{
    GENERATED_BODY()

    UPROPERTY(BlueprintReadOnly)
    FString Stage;

    UPROPERTY(BlueprintReadOnly)
    FString Label;

    UPROPERTY(BlueprintReadOnly)
    FString DisplayScore;

    UPROPERTY(BlueprintReadOnly)
    FString EvidenceText;

    UPROPERTY(BlueprintReadOnly)
    FString AiComment;
};

// -------------------------------------------------------
// 原有结构体：单轮对话
// -------------------------------------------------------
USTRUCT(BlueprintType)
struct FDialogueTurn
{
    GENERATED_BODY()

    UPROPERTY(BlueprintReadOnly)
    int32 TurnIndex;

    UPROPERTY(BlueprintReadOnly)
    FString DoctorText;

    UPROPERTY(BlueprintReadOnly)
    FString PatientText;

    UPROPERTY(BlueprintReadOnly)
    bool bHasScore;
};

// -------------------------------------------------------
// 新增结构体：总分信息
// -------------------------------------------------------
USTRUCT(BlueprintType)
struct FScoreSummary
{
    GENERATED_BODY()

    UPROPERTY(BlueprintReadOnly)
    float TotalScore = 0.f;

    UPROPERTY(BlueprintReadOnly)
    FString DisplayScore;

    UPROPERTY(BlueprintReadOnly)
    float Ratio = 0.f;
};

// -------------------------------------------------------
// 委托（保留，不影响其它面板使用广播）
// -------------------------------------------------------
DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(
    FOnScoreReceived,
    const TArray<FScoreItem>&,
    ScoreList
);

DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(
    FOnStageReportReceived,
    const TArray<FStageReport>&,
    StageReportList
);

DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(
    FOnDialogueHistoryReceived,
    const TArray<FDialogueTurn>&,
    TurnList
);

DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(
    FOnScoreSummaryReceived,
    const FScoreSummary&,
    ScoreSummary
);

UCLASS(BlueprintType)
class MYPROJECT_API UConsultationManager : public UObject
{
    GENERATED_BODY()

public:

    UFUNCTION(BlueprintCallable, Category = "MedicalSystem")
    void FinishConsultation(FString SessionID, FString SceneKey);

    // ---------------------------------------------------
    // 原有事件（保留）
    // ---------------------------------------------------

    UPROPERTY(BlueprintAssignable, Category = "MedicalSystem")
    FOnScoreReceived OnScoreReceived;

    UPROPERTY(BlueprintAssignable, Category = "MedicalSystem")
    FOnStageReportReceived OnStageReportReceived;

    UPROPERTY(BlueprintAssignable, Category = "MedicalSystem")
    FOnDialogueHistoryReceived OnDialogueHistoryReceived;

    UPROPERTY(BlueprintAssignable, Category = "MedicalSystem")
    FOnScoreSummaryReceived OnScoreSummaryReceived;

    // ---------------------------------------------------
    // 新增：缓存的总分数据，蓝图随时可直接GET，不依赖广播时序
    // ---------------------------------------------------
    UPROPERTY(BlueprintReadOnly, Category = "MedicalSystem")
    FScoreSummary CachedScoreSummary;

private:

    void OnFinishResponseReceived(
        FHttpRequestPtr Request,
        FHttpResponsePtr Response,
        bool bConnectedSuccessfully
    );
};