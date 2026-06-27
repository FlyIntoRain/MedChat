#include "SSEClient.h"
#include "Serialization/Archive.h" 
#include "HttpModule.h"
#include "Interfaces/IHttpResponse.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Sound/SoundWave.h"
#include "Misc/FeedbackContext.h" 
#include "Misc/FileHelper.h"
#include "Memory/SharedBuffer.h"
#include "Misc/Base64.h"
#include "Async/Async.h" 

#pragma pack(push, 1)
struct FWavHeader {
    char ChunkID[4] = { 'R', 'I', 'F', 'F' };
    int32 ChunkSize;
    char Format[4] = { 'W', 'A', 'V', 'E' };
    char Subchunk1ID[4] = { 'f', 'm', 't', ' ' };
    int32 Subchunk1Size = 16;
    int16 AudioFormat = 1;     // PCM 格式
    int16 NumChannels = 1;     // 单声道
    int32 SampleRate = 24000;   // 采样率
    int32 ByteRate = 48000;     // SampleRate * NumChannels * 2
    int16 BlockAlign = 2;       // NumChannels * 2
    int16 BitsPerSample = 16;   // 16位
    char Subchunk2ID[4] = { 'd', 'a', 't', 'a' };
    int32 Subchunk2Size;
};
#pragma pack(pop)

USSEClient* USSEClient::ConnectToSSE(UObject* WorldContextObject, const FString& URL, const FString& SessionID, const FString& AudioBase64, const FString& SceneKey)
{
    USSEClient* Client = NewObject<USSEClient>();
    Client->TargetURL = URL;
    Client->SessionID = SessionID;
    Client->AudioBase64 = AudioBase64;
    Client->SceneKey = SceneKey;
    Client->AccumulatedPatientText = TEXT("");
    Client->bIsTextMode = false;
    Client->bHasFinished = false;
    return Client;
}

USSEClient* USSEClient::ConnectToTextSSE(UObject* WorldContextObject, const FString& URL, const FString& SessionID, const FString& Message, const FString& SceneKey)
{
    USSEClient* Client = NewObject<USSEClient>();
    Client->TargetURL = URL;
    Client->SessionID = SessionID;
    Client->Message = Message;
    Client->SceneKey = SceneKey;
    Client->bIsTextMode = true;
    Client->AccumulatedPatientText = TEXT("");
    Client->bHasFinished = false;
    return Client;
}

class FSSEResponseStreamWriter : public FArchive
{
public:
    USSEClient* Owner;

    FSSEResponseStreamWriter(USSEClient* InOwner)
        : Owner(InOwner)
    {

    }

    virtual void Serialize(void* V, int64 Length) override
    {
        if (Owner && V && Length > 0)
        {
            // 当网卡收到数据包时，虚幻底层会自动将二进制数据灌入此函数，我们将其抛回给 USSEClient 处理
            Owner->OnRawBytesReceived(V, Length);
        }
    }
};

void USSEClient::Activate()
{
    TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Request = FHttpModule::Get().CreateRequest();
    Request->SetURL(TargetURL);
    Request->SetVerb(TEXT("POST"));
    Request->SetHeader(TEXT("Content-Type"), TEXT("application/json"));
    Request->SetHeader(TEXT("Accept"), TEXT("text/event-stream")); // 声明接收事件流

    // 构造请求体 JSON
    TSharedPtr<FJsonObject> JsonObject = MakeShared<FJsonObject>();
    JsonObject->SetStringField(TEXT("session_id"), SessionID);
    //JsonObject->SetStringField(TEXT("audio_base64"), AudioBase64);
    JsonObject->SetStringField(TEXT("scene_key"), SceneKey);
    if (bIsTextMode)
    {
        JsonObject->SetStringField(TEXT("message"), Message);
    }
    else
    {
        JsonObject->SetStringField(TEXT("audio_base64"), AudioBase64);
    }

    FString RequestBody;
    TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&RequestBody);
    FJsonSerializer::Serialize(JsonObject.ToSharedRef(), Writer);
    Request->SetContentAsString(RequestBody);

    // 绑定进度回调（用于实时流式读取）与结束回调
    TSharedRef<FSSEResponseStreamWriter> StreamWriter = MakeShared<FSSEResponseStreamWriter>(this);
    Request->SetResponseBodyReceiveStream(StreamWriter);
    Request->OnProcessRequestComplete().BindUObject(this, &USSEClient::OnRequestFinished);

    Request->ProcessRequest();
}

void USSEClient::OnRequestProgress(FHttpRequestPtr Request, uint64 BytesSent, uint64 BytesReceived)
{
    FHttpResponsePtr Response = Request->GetResponse();
    if (Response.IsValid())
    {
        int32 ResponseCode = Response->GetResponseCode();
        UE_LOG(LogTemp, Log, TEXT("[SSEClient] Progress Callback: Received %llu bytes, Status Code: %d"), BytesReceived, ResponseCode);

        // 如果后端报错（如 500 或 422 参数错误），这里应该能捕获到并打印错误内容
        if (ResponseCode != 200)
        {
            UE_LOG(LogTemp, Error, TEXT("[SSEClient] Server returned error: %s"), *Response->GetContentAsString());
            return;
        }

        FString FullContent = Response->GetContentAsString();
        // 发现有新下载的数据块到达
        if (FullContent.Len() > ProcessedLength)
        {
            FString NewChunk = FullContent.Mid(ProcessedLength);
            ProcessedLength = FullContent.Len();

            UE_LOG(LogTemp, Log, TEXT("[SSEClient] Received New Chunk (Len: %d)"), NewChunk.Len());
            ParseAndBroadcast(NewChunk);
        }
    }
    else
    {
        UE_LOG(LogTemp, Warning, TEXT("[SSEClient] Response is invalid during progress callback."));
    }
}

void USSEClient::ParseAndBroadcast(const FString& NewChunk)
{
    FString WorkingStr = BufferRemainder + NewChunk;
    BufferRemainder = TEXT("");

    TArray<FString> Lines;
    WorkingStr.ParseIntoArrayLines(Lines, false);

    for (int32 i = 0; i < Lines.Num(); ++i)
    {
        FString Line = Lines[i];

        if (i == Lines.Num() - 1 && !WorkingStr.EndsWith(TEXT("\n")) && !WorkingStr.EndsWith(TEXT("\r")))
        {
            BufferRemainder = Line;
            break;
        }

        if (Line.StartsWith(TEXT("data: ")))
        {
            FString JsonData = Line.RightChop(6).TrimStartAndEnd();

            if (JsonData.Equals(TEXT("[DONE]")))
            {
                TriggerStreamFinished();
                continue;
            }

            TSharedPtr<FJsonObject> ParsedJson;
            TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(JsonData);
            if (FJsonSerializer::Deserialize(Reader, ParsedJson) && ParsedJson.IsValid())
            {
                FString DoctorText = ParsedJson->GetStringField(TEXT("doctor_text"));
                FString CurrentPatientSentence = ParsedJson->GetStringField(TEXT("text"));
                FString AudioBase64Chunk = ParsedJson->GetStringField(TEXT("audio_base64_chunk"));
                FString AnimationTag = ParsedJson->GetStringField(TEXT("animation"));
                bool bIsDone = ParsedJson->GetBoolField(TEXT("is_done"));

                if (bIsDone)
                {
                    TriggerStreamFinished();
                }
                else
                {
                    AccumulatedPatientText += CurrentPatientSentence;
                    OnMessageReceived.Broadcast(DoctorText, CurrentPatientSentence, AccumulatedPatientText, AudioBase64Chunk, AnimationTag);
                }
            }
        }
    }
}

void USSEClient::OnRequestFinished(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSuccess)
{
    TriggerStreamFinished();
}

FString USSEClient::LoadFileToBase64(const FString& FilePath)
{
    TArray<uint8> FileData;
    if (FFileHelper::LoadFileToArray(FileData, *FilePath))
    {
        return FBase64::Encode(FileData);
    }
    return TEXT("");
}

bool USSEClient::DecodeBase64ToBytes(const FString& Base64String, TArray<uint8>& OutBytes)
{
    // 调用虚幻底层的 FBase64 解析器，直接写回字节数组，速度极快
    return FBase64::Decode(Base64String, OutBytes);
}

void USSEClient::ReleaseSoundWave(USoundWave* SoundWave)
{
    // 如果声音资产存在，且目前处于加锁状态，则解锁，允许垃圾回收器在下一帧安全回收它
    if (SoundWave && SoundWave->IsRooted())
    {
        SoundWave->RemoveFromRoot();
        UE_LOG(LogTemp, Log, TEXT("[SSEClient] USoundWave safely released"));
    }
}

TArray<uint8> USSEClient::SliceByteArray(const TArray<uint8>& Source, int32 StartIndex, int32 Count)
{
    TArray<uint8> Result;
    if (Source.Num() == 0 || StartIndex < 0 || StartIndex >= Source.Num() || Count <= 0) return Result;

    // 计算实际能裁剪的长度，防止越界
    int32 ActualCount = FMath::Min(Count, Source.Num() - StartIndex);

    Result.SetNumUninitialized(ActualCount);
    FMemory::Memcpy(Result.GetData(), Source.GetData() + StartIndex, ActualCount);
    return Result;
}

TArray<uint8> USSEClient::GetRawBytesFromSoundWaveAsset(USoundWave* SoundWave)
{
    TArray<uint8> Result;
    if (!SoundWave) return Result;

#if WITH_EDITORONLY_DATA
    // 在编辑器环境下，直接读取 SoundWave 资产的原始导入数据（BulkData）
    if (SoundWave->RawData.HasPayloadData())
    {
        // GetPayload() 返回 TFuture<FSharedBuffer>，调用 .Get() 同步阻断获取
        FSharedBuffer Buffer = SoundWave->RawData.GetPayload().Get();
        const uint8* DataPtr = reinterpret_cast<const uint8*>(Buffer.GetData());
        int32 DataSize = Buffer.GetSize();

        // 自动剥离标准的 44 字节 WAV 文件头，提取纯 PCM 裸字节
        if (DataSize > 44)
        {
            Result.SetNumUninitialized(DataSize - 44);
            FMemory::Memcpy(Result.GetData(), DataPtr + 44, DataSize - 44);
        }
    }
#endif
    return Result;
}

//文字新增
void USSEClient::SendChatMessage(
    const FString& URL,
    const FString& SessionID,
    const FString& Message,
    const FString& SceneKey,
    FString& Reply)
{
    Reply = TEXT("INIT");

    UE_LOG(LogTemp, Warning, TEXT("=== SendChatMessage Start ==="));
    // 构造请求体
    TSharedPtr<FJsonObject> JsonObject = MakeShared<FJsonObject>();
    JsonObject->SetStringField(TEXT("session_id"), SessionID);
    JsonObject->SetStringField(TEXT("message"), Message);
    JsonObject->SetStringField(TEXT("scene_key"), SceneKey);

    FString RequestBody;
    TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&RequestBody);
    FJsonSerializer::Serialize(JsonObject.ToSharedRef(), Writer);

    // 同步发送请求
    TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Request =
        FHttpModule::Get().CreateRequest();
    Request->SetURL(URL);
    UE_LOG(LogTemp, Warning,
        TEXT("URL=%s"),
        *URL);
    Request->SetVerb(TEXT("POST"));
    Request->SetHeader(TEXT("Content-Type"), TEXT("application/json"));
    Request->SetContentAsString(RequestBody);
    Request->ProcessRequest();

    UE_LOG(LogTemp, Warning, TEXT("Request Sent"));



    // 等待请求完成
    double StartTime = FPlatformTime::Seconds();
    while (Request->GetStatus() == EHttpRequestStatus::Processing)
    {
        FPlatformProcess::Sleep(0.01f);
        if (FPlatformTime::Seconds() - StartTime > 10.0)
            break;
    }

    // 解析返回的 JSON
    UE_LOG(LogTemp, Warning,
        TEXT("Request Status = %d"),
        (int32)Request->GetStatus());

    FHttpResponsePtr Response = Request->GetResponse();
    if (Response.IsValid())
    {
        UE_LOG(LogTemp, Warning,
            TEXT("ResponseCode=%d"),
            Response->GetResponseCode());

        UE_LOG(LogTemp, Warning,
            TEXT("ResponseBody=%s"),
            *Response->GetContentAsString());

        if (Response->GetResponseCode() == 200)
        {
            TSharedPtr<FJsonObject> ParsedJson;
            TSharedRef<TJsonReader<>> Reader =
                TJsonReaderFactory<>::Create(Response->GetContentAsString());

            if (FJsonSerializer::Deserialize(Reader, ParsedJson)
                && ParsedJson.IsValid())
            {
                Reply = ParsedJson->GetStringField(TEXT("reply"));

                UE_LOG(LogTemp, Warning,
                    TEXT("Reply=%s"),
                    *Reply);
            }
        }
        else
        {
            UE_LOG(LogTemp, Error,
                TEXT("HTTP Error Code=%d"),
                Response->GetResponseCode());
        }
    }
    else
    {
        UE_LOG(LogTemp, Error,
            TEXT("Response Invalid"));
    }

}

void USSEClient::SendAdviceMessage(
    const FString& URL,
    const FString& SessionID,
    const FString& SceneKey,
    const FString& Message,
    FString& Advice)
{
    Advice = TEXT("INIT");

    // 构造请求体
    TSharedPtr<FJsonObject> JsonObject = MakeShared<FJsonObject>();
    JsonObject->SetStringField(TEXT("session_id"), SessionID);
    JsonObject->SetStringField(TEXT("scene_key"), SceneKey);
    if (!Message.IsEmpty())
    {
        JsonObject->SetStringField(TEXT("message"), Message);
    }

    FString RequestBody;
    TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&RequestBody);
    FJsonSerializer::Serialize(JsonObject.ToSharedRef(), Writer);

    TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Request =
        FHttpModule::Get().CreateRequest();
    Request->SetURL(URL); // "http://127.0.0.1:8000/api/chat/advice"
    Request->SetVerb(TEXT("POST"));
    Request->SetHeader(TEXT("Content-Type"), TEXT("application/json"));
    Request->SetContentAsString(RequestBody);
    Request->ProcessRequest();

    // 等待请求完成，最多10秒
    double StartTime = FPlatformTime::Seconds();
    while (Request->GetStatus() == EHttpRequestStatus::Processing)
    {
        FPlatformProcess::Sleep(0.01f);
        if (FPlatformTime::Seconds() - StartTime > 10.0)
        {
            UE_LOG(LogTemp, Error, TEXT("[Advice] 请求超时"));
            break;
        }
    }

    FHttpResponsePtr Response = Request->GetResponse();
    if (Response.IsValid() && Response->GetResponseCode() == 200)
    {
        TSharedPtr<FJsonObject> ParsedJson;
        TSharedRef<TJsonReader<>> Reader =
            TJsonReaderFactory<>::Create(Response->GetContentAsString());

        if (FJsonSerializer::Deserialize(Reader, ParsedJson) && ParsedJson.IsValid())
        {
            Advice = ParsedJson->GetStringField(TEXT("advice"));
            UE_LOG(LogTemp, Warning, TEXT("[Advice] 获取成功: %s"), *Advice);
        }
    }
    else
    {
        UE_LOG(LogTemp, Error, TEXT("[Advice] 请求失败，Code=%d"),
            Response.IsValid() ? Response->GetResponseCode() : -1);
    }
}

void USSEClient::TriggerStreamFinished()
{
    AsyncTask(ENamedThreads::GameThread, [this]() {
        if (!bHasFinished)
        {
            bHasFinished = true;
            OnStreamFinished.Broadcast();

            SetReadyToDestroy();
        }
    });
}

void USSEClient::OnRawBytesReceived(void* InData, int64 InLength)
{
    if (InData && InLength > 0)
    {
        // 1. 先在后台线程瞬间拷贝出原始字节数据，保持极速响应
        TArray<uint8> Bytes;
        Bytes.SetNumUninitialized(InLength);
        FMemory::Memcpy(Bytes.GetData(), InData, InLength);
        Bytes.Add(0); // 补 \0 结束符

        // 2. 创建弱引用，防止在派发到主线程期间对象被 GC 销毁导致闪退
        TWeakObjectPtr<USSEClient> WeakThis(this);

        // 3. 【核心安全修改】：使用 AsyncTask 强行将后续的字符串转换、JSON解析、以及 OnMessageReceived.Broadcast() 
        // 派发到游戏主线程（GameThread）中执行！彻底根除任何非主线程调用蓝图事件导致的 ProcessEvent 崩溃！
        AsyncTask(ENamedThreads::GameThread, [WeakThis, Bytes]() {
            if (WeakThis.IsValid())
            {
                FString NewChunk = FString(UTF8_TO_TCHAR(reinterpret_cast<const char*>(Bytes.GetData())));
                if (!NewChunk.IsEmpty())
                {
                    WeakThis->ParseAndBroadcast(NewChunk);
                }
            }
            });
    }
}
