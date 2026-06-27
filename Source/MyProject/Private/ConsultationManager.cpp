#include "ConsultationManager.h"
#include "Json.h"
#include "JsonUtilities.h"

void UConsultationManager::FinishConsultation(FString SessionID, FString SceneKey)
{
    UE_LOG(LogTemp, Warning, TEXT("--- Manager 实例指针: %p ---"), this);
    UE_LOG(LogTemp, Warning, TEXT("--- 评分接口已触发！---"));

    TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Request = FHttpModule::Get().CreateRequest();
    Request->OnProcessRequestComplete().BindUObject(this, &UConsultationManager::OnFinishResponseReceived);
    Request->SetURL("http://127.0.0.1:8000/api/chat/finish");
    Request->SetVerb("POST");
    Request->SetHeader("Content-Type", "application/json");

    TSharedPtr<FJsonObject> JsonObject = MakeShareable(new FJsonObject());
    JsonObject->SetStringField("session_id", SessionID);
    JsonObject->SetStringField("scene_key", SceneKey);

    FString JsonString;
    TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&JsonString);
    FJsonSerializer::Serialize(JsonObject.ToSharedRef(), Writer);

    Request->SetContentAsString(JsonString);
    Request->ProcessRequest();
}

void UConsultationManager::OnFinishResponseReceived(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bConnectedSuccessfully)
{
    UE_LOG(LogTemp, Warning, TEXT("--- 正在广播数据的 Manager 指针: %p ---"), this);

    if (!bConnectedSuccessfully || !Response.IsValid())
    {
        UE_LOG(LogTemp, Error, TEXT("HTTP 请求失败或响应无效"));
        return;
    }

    FString JsonString = Response->GetContentAsString();
    TSharedPtr<FJsonObject> RootObject;
    TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(JsonString);

    if (!FJsonSerializer::Deserialize(Reader, RootObject))
    {
        UE_LOG(LogTemp, Error, TEXT("JSON 反序列化失败"));
        return;
    }

    // -------------------------------------------------------
    // 新增逻辑：解析总分信息（并缓存，供蓝图随时GET，不依赖广播时序）
    // -------------------------------------------------------
    {
        FScoreSummary ScoreSummary;

        // 1. 获取 DisplayScore (例如 "17/20")
        if (RootObject->HasField(TEXT("display_score")))
        {
            ScoreSummary.DisplayScore = RootObject->GetStringField(TEXT("display_score"));
        }

        // 2. 获取 TotalScore
        const TSharedPtr<FJsonObject>* ReportObjPtr;
        if (RootObject->TryGetObjectField(TEXT("report"), ReportObjPtr))
        {
            if ((*ReportObjPtr)->HasField(TEXT("total_score")))
            {
                ScoreSummary.TotalScore = (*ReportObjPtr)->GetNumberField(TEXT("total_score"));
            }
        }

        // 3. 计算 Ratio (比例)：从 "17/20" 拆分出分子分母
        if (!ScoreSummary.DisplayScore.IsEmpty())
        {
            TArray<FString> Parts;
            ScoreSummary.DisplayScore.ParseIntoArray(Parts, TEXT("/"), true);

            if (Parts.Num() == 2)
            {
                float CurrentScore = FCString::Atof(*Parts[0]);
                float MaxScore = FCString::Atof(*Parts[1]);

                if (MaxScore > 0)
                {
                    ScoreSummary.Ratio = CurrentScore / MaxScore;
                }
            }
        }

        // 缓存，蓝图可直接 GET CachedScoreSummary，不再依赖广播时序
        CachedScoreSummary = ScoreSummary;

        OnScoreSummaryReceived.Broadcast(ScoreSummary);

        UE_LOG(LogTemp, Warning, TEXT("--- 广播总分: %.1f | 显示: %s | 比例Ratio: %f ---"),
            ScoreSummary.TotalScore, *ScoreSummary.DisplayScore, ScoreSummary.Ratio);
    }

    // -------------------------------------------------------
    // 原有逻辑1：解析 report.score_details，广播 OnScoreReceived
    // -------------------------------------------------------
    {
        TArray<FScoreItem> ScoreList;
        const TSharedPtr<FJsonObject>* ReportObjPtr;
        if (RootObject->TryGetObjectField(TEXT("report"), ReportObjPtr))
        {
            const TArray<TSharedPtr<FJsonValue>>* DetailsArray;
            if ((*ReportObjPtr)->TryGetArrayField(TEXT("score_details"), DetailsArray))
            {
                for (const auto& Value : *DetailsArray)
                {
                    TSharedPtr<FJsonObject> ItemObj = Value->AsObject();
                    if (!ItemObj.IsValid()) continue;

                    FScoreItem Item;
                    Item.Stage = ItemObj->GetStringField(TEXT("stage"));
                    Item.Desc = ItemObj->GetStringField(TEXT("description"));
                    Item.Score = (int32)ItemObj->GetNumberField(TEXT("score"));
                    ScoreList.Add(Item);
                }
            }
        }
        OnScoreReceived.Broadcast(ScoreList);
        UE_LOG(LogTemp, Warning, TEXT("--- OnScoreReceived 已广播，共 %d 条 ---"), ScoreList.Num());
    }

    // -------------------------------------------------------
    // 原有逻辑2：解析 stage_report，广播 OnStageReportReceived
    // -------------------------------------------------------
    {
        TArray<FStageReport> StageReportList;
        const TArray<TSharedPtr<FJsonValue>>* StageArray;

        if (RootObject->TryGetArrayField(TEXT("stage_report"), StageArray))
        {
            for (const auto& StageValue : *StageArray)
            {
                TSharedPtr<FJsonObject> StageObj = StageValue->AsObject();
                if (!StageObj.IsValid()) continue;

                FStageReport StageReport;
                StageReport.Stage = StageObj->GetStringField(TEXT("stage"));
                StageReport.Label = StageObj->GetStringField(TEXT("label"));
                StageReport.DisplayScore = StageObj->GetStringField(TEXT("display_score"));
                StageReport.AiComment = StageObj->GetStringField(TEXT("ai_comment"));

                const TArray<TSharedPtr<FJsonValue>>* EvidenceArray;
                if (StageObj->TryGetArrayField(TEXT("key_evidence"), EvidenceArray))
                {
                    TArray<FString> Lines;
                    for (const auto& EvidenceValue : *EvidenceArray)
                    {
                        FString Line = EvidenceValue->AsString();
                        if (!Line.IsEmpty()) Lines.Add(Line);
                    }
                    StageReport.EvidenceText = FString::Join(Lines, TEXT("\n"));
                }
                else
                {
                    StageReport.EvidenceText = TEXT("");
                }

                StageReportList.Add(StageReport);
            }
        }

        OnStageReportReceived.Broadcast(StageReportList);
        UE_LOG(LogTemp, Warning, TEXT("--- OnStageReportReceived 已广播，共 %d 个阶段 ---"), StageReportList.Num());
    }

    // -------------------------------------------------------
    // 原有逻辑3：解析 dialogue_history，配对成轮次，广播 OnDialogueHistoryReceived
    // -------------------------------------------------------
    {
        TArray<FDialogueTurn> TurnList;

        TArray<FString> CommandPhrases;   // 第12条命令式词
        TArray<FString> JargonWords;      // 第19条专业术语词

        const TSharedPtr<FJsonObject>* ReportObjPtr;
        if (RootObject->TryGetObjectField(TEXT("report"), ReportObjPtr))
        {
            const TArray<TSharedPtr<FJsonValue>>* CommandArray;
            if ((*ReportObjPtr)->TryGetArrayField(TEXT("command_violations"), CommandArray))
            {
                for (const auto& Val : *CommandArray)
                {
                    TSharedPtr<FJsonObject> Obj = Val->AsObject();
                    if (!Obj.IsValid()) continue;
                    FString Text = Obj->GetStringField(TEXT("text"));
                    if (!Text.IsEmpty()) CommandPhrases.Add(Text);
                }
            }

            const TArray<TSharedPtr<FJsonValue>>* JargonArray;
            if ((*ReportObjPtr)->TryGetArrayField(TEXT("jargon_violations"), JargonArray))
            {
                for (const auto& Val : *JargonArray)
                {
                    TSharedPtr<FJsonObject> Obj = Val->AsObject();
                    if (!Obj.IsValid()) continue;
                    FString Text = Obj->GetStringField(TEXT("text"));
                    if (!Text.IsEmpty()) JargonWords.Add(Text);
                }
            }
        }

        const TArray<TSharedPtr<FJsonValue>>* HistoryArray;
        if (RootObject->TryGetArrayField(TEXT("dialogue_history"), HistoryArray))
        {
            int32 TurnIndex = 1;
            int32 i = 0;

            while (i < HistoryArray->Num())
            {
                TSharedPtr<FJsonObject> Msg = (*HistoryArray)[i]->AsObject();
                if (Msg.IsValid() && Msg->GetStringField(TEXT("role")) == TEXT("user"))
                    break;
                i++;
            }

            while (i < HistoryArray->Num())
            {
                TSharedPtr<FJsonObject> DoctorMsg = (*HistoryArray)[i]->AsObject();
                if (!DoctorMsg.IsValid() || DoctorMsg->GetStringField(TEXT("role")) != TEXT("user"))
                {
                    i++;
                    continue;
                }

                FString DoctorContent = DoctorMsg->GetStringField(TEXT("content"));

                FString PatientContent = TEXT("");
                if (i + 1 < HistoryArray->Num())
                {
                    TSharedPtr<FJsonObject> PatientMsg = (*HistoryArray)[i + 1]->AsObject();
                    if (PatientMsg.IsValid() && PatientMsg->GetStringField(TEXT("role")) == TEXT("assistant"))
                    {
                        PatientContent = PatientMsg->GetStringField(TEXT("content"));
                    }
                }

                bool bHasScore = true;
                for (const FString& Phrase : CommandPhrases)
                {
                    if (DoctorContent == Phrase) { bHasScore = false; break; }
                }
                if (bHasScore)
                {
                    for (const FString& Jargon : JargonWords)
                    {
                        if (DoctorContent == Jargon) { bHasScore = false; break; }
                    }
                }

                FDialogueTurn Turn;
                Turn.TurnIndex = TurnIndex;
                Turn.DoctorText = DoctorContent;
                Turn.PatientText = PatientContent;
                Turn.bHasScore = bHasScore;
                TurnList.Add(Turn);

                UE_LOG(LogTemp, Warning, TEXT("第%d轮 | 医生: %s | 得分: %s"),
                    TurnIndex,
                    *DoctorContent.Left(30),
                    bHasScore ? TEXT("是") : TEXT("否"));

                TurnIndex++;
                i += 2;
            }
        }

        OnDialogueHistoryReceived.Broadcast(TurnList);
        UE_LOG(LogTemp, Warning, TEXT("--- OnDialogueHistoryReceived 已广播，共 %d 轮 ---"), TurnList.Num());
    }
}