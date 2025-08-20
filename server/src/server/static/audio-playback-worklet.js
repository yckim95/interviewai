// source: https://github.com/Azure-Samples/aisearch-openai-rag-audio/blob/7f685a8969e3b63e8c3ef345326c21f5ab82b1c3/app/frontend/public/audio-playback-worklet.js
class AudioPlaybackProcessor extends AudioWorkletProcessor {
    constructor() {
        super();
        this.buffer = [];
        this.amplitudeBuffer = new Float32Array(128); // 립싱크용 진폭 버퍼
        this.smoothingFactor = 0.1; // 더 빠른 반응을 위해 감소
        this.lastAmplitude = 0;
        this.frameCount = 0; // 프레임 카운터 추가

        this.port.onmessage = (event) => {
            if (event.data) {
                // PCM 16비트 데이터를 Float32로 변환
                const pcm16Data = new Int16Array(event.data);
                const float32Data = new Float32Array(pcm16Data.length);
                
                let maxAmplitude = 0;
                for (let i = 0; i < pcm16Data.length; i++) {
                    // 샘플을 -1.0 ~ 1.0 범위로 정규화
                    float32Data[i] = pcm16Data[i] / 32768.0;
                    // 진폭 계산을 위해 절대값의 최대치 추적
                    maxAmplitude = Math.max(maxAmplitude, Math.abs(float32Data[i]));
                }

                // 진폭 스무딩 처리 - 더 민감하게
                this.lastAmplitude = this.lastAmplitude * (1 - this.smoothingFactor) + 
                                   maxAmplitude * this.smoothingFactor;
                
                // 더 자주 진폭 데이터 전송 (매 프레임마다)
                this.port.postMessage({
                    type: 'amplitude',
                    value: Math.max(this.lastAmplitude, maxAmplitude), // 즉시 반응을 위해 최대값 사용
                    rawAmplitude: maxAmplitude, // 원시 진폭값도 전송
                    hasAudio: maxAmplitude > 0.001 // 오디오 존재 여부
                });

                this.buffer.push(...float32Data);
            }
        };
    }

    process(inputs, outputs, parameters) {
        const output = outputs[0];
        const channel = output[0];
        const bufferSize = channel.length;

        if (this.buffer.length >= bufferSize) {
            // 버퍼에 충분한 데이터가 있으면 처리
            channel.set(this.buffer.slice(0, bufferSize));
            this.buffer = this.buffer.slice(bufferSize);
        } else {
            // 버퍼가 부족하면 남은 데이터로 채우고 나머지는 0으로
            const remainingData = this.buffer;
            channel.fill(0);
            if (remainingData.length > 0) {
                channel.set(remainingData);
                this.buffer = [];
            }
        }

        return true;
    }
}

registerProcessor("audio-playback-processor", AudioPlaybackProcessor);
