#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintAsyncActionBase.h"
#include "Interfaces/IHttpRequest.h"
#include "SSEClient.generated.h"

// 声明多播动态委托，用于向蓝图输出实时数据
DECLARE_DYNAMIC_MULTICAST_DELEGATE_FiveParams(FOnSSEReceived,
    const FString&, DoctorText,
    const FString&, CurrentPatientSentence,
    const FString&, FullPatientReply,
    const FString&, AudioBase64Chunk,
    const FString&, AnimationTag
); 
DECLARE_DYNAMIC_MULTICAST_DELEGATE(FOnSSEFinished);

UCLASS()
class MYPROJECT_API USSEClient: public UBlueprintAsyncActionBase
{
    GENERATED_BODY()

public:
    // 当收到后端返回的一个完整短句和对应的本地音频路径时触发
    UPROPERTY(BlueprintAssignable)
    FOnSSEReceived OnMessageReceived;

    // 当流生成结束时触发
    UPROPERTY(BlueprintAssignable)
    FOnSSEFinished OnStreamFinished;

    UFUNCTION(BlueprintCallable, meta = (BlueprintInternalUseOnly = "true", WorldContext = "WorldContextObject"), Category = "HTTP|SSE")
    static USSEClient* ConnectToSSE(UObject* WorldContextObject, const FString& URL, const FString& SessionID, const FString& AudioBase64, const FString& SceneKey);

    UFUNCTION(BlueprintCallable, meta = (BlueprintInternalUseOnly = "true", WorldContext = "WorldContextObject"), Category = "HTTP|SSE")
    static USSEClient* ConnectToTextSSE(UObject* WorldContextObject, const FString& URL, const FString& SessionID, const FString& Message, const FString& SceneKey);

    virtual void Activate() override;

    // 辅助节点：将本地文件读取并转化为 Base64 字符串
    UFUNCTION(BlueprintCallable, Category = "HTTP|SSE")
    static FString LoadFileToBase64(const FString& FilePath);

    UFUNCTION(BlueprintCallable, Category = "HTTP|SSE")
    static bool DecodeBase64ToBytes(const FString& Base64String, TArray<uint8>& OutBytes);

    UFUNCTION(BlueprintCallable, Category = "HTTP|SSE")
    static void ReleaseSoundWave(USoundWave* SoundWave);

    UFUNCTION(BlueprintCallable, Category = "HTTP|SSE")
    static TArray<uint8> SliceByteArray(const TArray<uint8>& Source, int32 StartIndex, int32 Count);

    UFUNCTION(BlueprintCallable, Category = "HTTP|SSE")
    static TArray<uint8> GetRawBytesFromSoundWaveAsset(USoundWave* SoundWave);

    void OnRawBytesReceived(void* InData, int64 InLength);

    //文字新增
    UFUNCTION(BlueprintCallable, Category = "HTTP")
    static void SendChatMessage(
        const FString& URL,
        const FString& SessionID,
        const FString& Message,
        const FString& SceneKey,
        FString& Reply
    );

    UFUNCTION(BlueprintCallable, Category = "HTTP")
    static void SendAdviceMessage(
        const FString& URL,
        const FString& SessionID,
        const FString& SceneKey,
        const FString& Message,
        FString& Advice
    );


private:
    FString TargetURL;
    FString SessionID;
    FString AudioBase64;
    FString SceneKey;

    FString Message;
    bool bIsTextMode = false;

    int32 ProcessedLength = 0; // 记录已经处理过的字符长度，防止重复解析
    FString BufferRemainder;   // 记录由于网络分包导致的半截 JSON 数据

    FString AccumulatedPatientText;

    bool bHasFinished = false;

    void TriggerStreamFinished();

    void OnRequestProgress(FHttpRequestPtr Request, uint64 BytesSent, uint64 BytesReceived);
    void OnRequestFinished(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSuccess);
    void ParseAndBroadcast(const FString& NewChunk);
};