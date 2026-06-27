#include "HttpChatClient.h"
#include "HttpModule.h"
#include "Interfaces/IHttpResponse.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

UHttpChatClient* UHttpChatClient::SendChatRequest(UObject* WorldContextObject, const FString& URL, const FString& SessionID, const FString& SceneKey, const FString& AudioBase64)
{
    UHttpChatClient* Client = NewObject<UHttpChatClient>();
    Client->TargetURL = URL;
    Client->SessionID = SessionID;
    Client->SceneKey = SceneKey;
    Client->AudioBase64 = AudioBase64;
    return Client;
}

void UHttpChatClient::Activate()
{
    TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Request = FHttpModule::Get().CreateRequest();
    Request->SetURL(TargetURL);
    Request->SetVerb(TEXT("POST"));
    Request->SetHeader(TEXT("Content-Type"), TEXT("application/json"));

    // 构造请求体 JSON (完全匹配后端的 AudioRequest 字段)
    TSharedPtr<FJsonObject> JsonObject = MakeShared<FJsonObject>();
    JsonObject->SetStringField(TEXT("session_id"), SessionID);
    JsonObject->SetStringField(TEXT("scene_key"), SceneKey);
    JsonObject->SetStringField(TEXT("audio_base64"), AudioBase64);

    FString RequestBody;
    TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&RequestBody);
    FJsonSerializer::Serialize(JsonObject.ToSharedRef(), Writer);
    Request->SetContentAsString(RequestBody);

    // 绑定请求完成的回调函数并处理
    Request->OnProcessRequestComplete().BindUObject(this, &UHttpChatClient::OnResponseReceived);
    Request->ProcessRequest();
}

void UHttpChatClient::OnResponseReceived(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSuccess)
{
    if (bSuccess && Response.IsValid() && Response->GetResponseCode() == 200)
    {
        FString ResponseStr = Response->GetContentAsString();
        TSharedPtr<FJsonObject> ParsedJson;
        TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(ResponseStr);

        // 解析后端返回的标准的 JSON 数据
        if (FJsonSerializer::Deserialize(Reader, ParsedJson) && ParsedJson.IsValid())
        {
            FString RecognizedText = ParsedJson->GetStringField(TEXT("recognized_text"));
            FString ReplyText = ParsedJson->GetStringField(TEXT("reply"));        // 匹配后端 reply 字段
            FString ReplyBase64 = ParsedJson->GetStringField(TEXT("reply_base64"));  // 匹配后端 reply_base64 字段

            OnSuccess.Broadcast(RecognizedText, ReplyText, ReplyBase64);
            return;
        }
    }

    OnFailure.Broadcast();
}