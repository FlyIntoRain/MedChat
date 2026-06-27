#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintAsyncActionBase.h"
#include "Interfaces/IHttpRequest.h"
#include "HttpChatClient.generated.h"

// 声明多播动态委托：成功时向蓝图返回识别出的文字、AI的文字回复、以及合成好的音频 Base64 字符串
DECLARE_DYNAMIC_MULTICAST_DELEGATE_ThreeParams(FOnHttpChatCompleted, const FString&, RecognizedText, const FString&, ReplyText, const FString&, ReplyBase64);
DECLARE_DYNAMIC_MULTICAST_DELEGATE(FOnHttpChatFailed);

UCLASS()
class MYPROJECT_API UHttpChatClient : public UBlueprintAsyncActionBase
{
    GENERATED_BODY()

public:
    UPROPERTY(BlueprintAssignable)
    FOnHttpChatCompleted OnSuccess;

    UPROPERTY(BlueprintAssignable)
    FOnHttpChatFailed OnFailure;

    /**
     * 发送原生 HTTP POST 请求（纯内存、一问一答）
     * @param URL 后端地址 (http://127.0.0.1:8000/api/chat/audio_to_text)
     * @param SessionID 会话 ID
     * @param SceneKey 场景 Key
     * @param AudioBase64 医生说话的语音 Base64 字符串
     */
    UFUNCTION(BlueprintCallable, meta = (BlueprintInternalUseOnly = "true", WorldContext = "WorldContextObject"), Category = "HTTP|Chat")
    static UHttpChatClient* SendChatRequest(UObject* WorldContextObject, const FString& URL, const FString& SessionID, const FString& SceneKey, const FString& AudioBase64);

    virtual void Activate() override;

private:
    FString TargetURL;
    FString SessionID;
    FString SceneKey;
    FString AudioBase64;

    void OnResponseReceived(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSuccess);
};