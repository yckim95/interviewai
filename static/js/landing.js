import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

class AvatarController {
    constructor() {
        this.scene = null;
        this.camera = null;
        this.renderer = null;
        this.avatar = null;
        this.controls = null;
        this.headBone = null;
        this.spineBone = null;
        this.animationMixer = null;
    }

    async init() {
        // Three.js 초기화
        this.scene = new THREE.Scene();
        this.scene.background = new THREE.Color(0xf5f6fa);

        const container = document.getElementById('avatar-canvas');
        const width = container.clientWidth;
        const height = container.clientHeight;

        this.camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 1000);
        this.camera.position.set(0, 1.65, 1.0);
        this.camera.lookAt(0, 1.6, 0);

        this.renderer = new THREE.WebGLRenderer({
            canvas: container,
            antialias: true
        });
        this.renderer.setSize(width, height);
        this.renderer.setPixelRatio(window.devicePixelRatio);

        // 조명 설정
        const ambientLight = new THREE.AmbientLight(0xffffff, 0.5);
        this.scene.add(ambientLight);

        const directionalLight = new THREE.DirectionalLight(0xffffff, 1);
        directionalLight.position.set(0, 1, 2);
        this.scene.add(directionalLight);

        try {
            const loader = new GLTFLoader();
            const avatarUrl = 'https://models.readyplayer.me/68773fd44e9591b0e2f59052.glb';
            const gltf = await loader.loadAsync(avatarUrl);
            
            this.avatar = gltf.scene;
            this.scene.add(this.avatar);

            // 본 찾기
            this.avatar.traverse(object => {
                if (object.isBone) {
                    const name = object.name.toLowerCase();
                    if (object.name === 'Head' || name.includes('head')) this.headBone = object;
                    if (object.name === 'Spine' || name.includes('spine')) this.spineBone = object;
                }
            });

            // 애니메이션 설정
            if (gltf.animations.length > 0) {
                this.animationMixer = new THREE.AnimationMixer(this.avatar);
                const idleAnimation = gltf.animations[0];
                this.animationMixer.clipAction(idleAnimation).play();
            }

            // 컨트롤 설정
            this.controls = new OrbitControls(this.camera, this.renderer.domElement);
            this.controls.enableDamping = true;
            this.controls.dampingFactor = 0.05;
            this.controls.minDistance = 0.5;
            this.controls.maxDistance = 5;
            this.controls.target.set(0, 1.6, 0);

            // 렌더링 시작
            this.animate();

            // 창 크기 변경 이벤트 리스너
            window.addEventListener('resize', () => this.resize());

        } catch (error) {
            console.error('아바타 로드 실패:', error);
            throw error;
        }
    }

    animate() {
        requestAnimationFrame(() => this.animate());

        const delta = 0.016;
        const time = Date.now() * 0.001;

        if (this.controls) {
            this.controls.update();
        }

        if (this.animationMixer) {
            this.animationMixer.update(delta);
        }

        // 자연스러운 움직임
        if (this.spineBone) {
            this.spineBone.rotation.y = Math.sin(time * 0.5) * 0.03;
        }

        if (this.headBone) {
            this.headBone.rotation.y = Math.sin(time * 0.7) * 0.05;
            this.headBone.rotation.x = Math.sin(time * 0.5) * 0.03;
        }

        this.renderer.render(this.scene, this.camera);
    }

    resize() {
        if (!this.camera || !this.renderer) return;

        const container = document.getElementById('avatar-canvas');
        const width = container.clientWidth;
        const height = container.clientHeight;

        this.camera.aspect = width / height;
        this.camera.updateProjectionMatrix();
        this.renderer.setSize(width, height);
    }
}

document.addEventListener('DOMContentLoaded', async () => {
    // 아바타 초기화
    try {
        const avatarController = new AvatarController();
        await avatarController.init();
    } catch (error) {
        console.error('아바타 초기화 실패:', error);
    }

    // 요소 선택
    const startButton = document.getElementById('start-interview');
    const consentCheckboxes = document.querySelectorAll('.consent-item input[type="checkbox"]');
    const testButtons = document.querySelectorAll('.test-button');
    const webcamPreview = document.getElementById('webcam-preview');

    // 장비 테스트 상태 관리
    const deviceTestStatus = {
        mic: false,
        webcam: false,
        network: false
    };

    // 시작 버튼 활성화 체크
    function checkStartButtonStatus() {
        const allConsentsChecked = Array.from(consentCheckboxes).every(checkbox => checkbox.checked);
        const allDevicesTested = Object.values(deviceTestStatus).every(status => status);
        
        startButton.disabled = !(allConsentsChecked && allDevicesTested);

        // 요구사항 체크 아이콘 업데이트
        const consentCheckIcon = document.getElementById('consent-check-icon');
        const deviceCheckIcon = document.getElementById('device-check-icon');

        if (allConsentsChecked) {
            consentCheckIcon.textContent = '✅';
            consentCheckIcon.parentElement.classList.add('completed');
        } else {
            consentCheckIcon.textContent = '⚪';
            consentCheckIcon.parentElement.classList.remove('completed');
        }

        if (allDevicesTested) {
            deviceCheckIcon.textContent = '✅';
            deviceCheckIcon.parentElement.classList.add('completed');
        } else {
            deviceCheckIcon.textContent = '⚪';
            deviceCheckIcon.parentElement.classList.remove('completed');
        }
    }

    // 동의 체크박스 이벤트 리스너
    consentCheckboxes.forEach(checkbox => {
        checkbox.addEventListener('change', checkStartButtonStatus);
    });

    // 상세 정보 토글 버튼 이벤트 리스너
    const detailButtons = document.querySelectorAll('.consent-detail-btn');
    detailButtons.forEach(button => {
        button.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            
            const consentType = button.dataset.consent;
            const detailElement = document.getElementById(`${consentType}-detail`);
            
            // 다른 모든 상세 정보 닫기
            document.querySelectorAll('.consent-detail').forEach(detail => {
                if (detail !== detailElement) {
                    detail.classList.remove('active');
                }
            });
            
            // 현재 상세 정보 토글
            detailElement.classList.toggle('active');
            
            // 버튼 아이콘 회전 효과
            button.classList.toggle('active');
        });
    });

    // 체크박스 레이블 클릭 시 상세 정보 닫지 않기
    const consentLabels = document.querySelectorAll('.consent-item');
    consentLabels.forEach(label => {
        label.addEventListener('click', (e) => {
            if (e.target.closest('.consent-detail-btn')) {
                e.preventDefault();
            }
        });
    });

    // 상태 업데이트 함수
    function updateTestStatus(deviceId, status, message) {
        const statusElement = document.querySelector(`#${deviceId}-test .test-status`);
        const buttonElement = document.querySelector(`#${deviceId}-test .test-button`);
        const buttonIcon = buttonElement.querySelector('.button-icon');
        const buttonText = buttonElement.querySelector('.button-text');
        
        statusElement.className = `test-status status-${status}`;
        const statusIcon = statusElement.querySelector('.status-icon');
        const statusText = statusElement.querySelector('.status-text');
        
        switch (status) {
            case 'success':
                statusIcon.textContent = '✅';
                buttonIcon.textContent = '✓';
                buttonText.textContent = '테스트 완료';
                buttonElement.disabled = true;
                deviceTestStatus[deviceId] = true;
                break;
            case 'error':
                statusIcon.textContent = '❌';
                buttonIcon.textContent = '↻';
                buttonText.textContent = '다시 시도';
                deviceTestStatus[deviceId] = false;
                break;
            case 'pending':
                statusIcon.textContent = '⏳';
                buttonIcon.textContent = '⏹';
                buttonText.textContent = '테스트 중단';
                break;
            default:
                statusIcon.textContent = '⚪';
                buttonIcon.textContent = '▶';
                buttonText.textContent = '테스트 시작';
        }
        
        statusText.textContent = message;
        checkStartButtonStatus();
    }

    // 마이크 테스트
    let micStream = null;
    let micAnalyser = null;
    let micAnimationFrame = null;
    let mediaRecorder = null;
    let audioChunks = [];
    let audioPlayer = null;

    async function testMicrophone() {
        const micTest = document.querySelector('#mic-test');
        const levelBar = micTest.querySelector('.mic-level-bar');
        const button = micTest.querySelector('.test-button');
        const buttonText = button.querySelector('.button-text');
        const buttonIcon = button.querySelector('.button-icon');

        // 이미 테스트 중이면 중단
        if (micStream) {
            stopMicrophoneTest();
            return;
        }

        try {
            // 이전 상태 초기화
            if (audioPlayer) {
                audioPlayer.remove();
                audioPlayer = null;
            }
            audioChunks = [];

            updateTestStatus('mic', 'pending', '마이크 테스트 중...');
            buttonText.textContent = '녹음 중지';
            buttonIcon.textContent = '⏹';
            
            micStream = await navigator.mediaDevices.getUserMedia({ 
                audio: { 
                    echoCancellation: true,
                    noiseSuppression: true,
                    autoGainControl: true
                } 
            });

            const audioContext = new (window.AudioContext || window.webkitAudioContext)();
            const source = audioContext.createMediaStreamSource(micStream);
            micAnalyser = audioContext.createAnalyser();
            micAnalyser.fftSize = 256;
            source.connect(micAnalyser);

            const bufferLength = micAnalyser.frequencyBinCount;
            const dataArray = new Uint8Array(bufferLength);

            function analyseMicrophoneLevel() {
                micAnalyser.getByteFrequencyData(dataArray);
                const average = dataArray.reduce((a, b) => a + b) / bufferLength;
                const level = Math.min(100, (average / 128) * 100);
                levelBar.style.width = `${level}%`;
                micAnimationFrame = requestAnimationFrame(analyseMicrophoneLevel);
            }

            analyseMicrophoneLevel();

            // 녹음 시작
            mediaRecorder = new MediaRecorder(micStream, {
                mimeType: 'audio/webm;codecs=opus'
            });
            
            mediaRecorder.ondataavailable = (event) => {
                if (event.data.size > 0) {
                    audioChunks.push(event.data);
                }
            };

            mediaRecorder.onstop = async () => {
                const audioBlob = new Blob(audioChunks, { type: 'audio/webm' });
                const audioUrl = URL.createObjectURL(audioBlob);
                
                // 이전 오디오 플레이어가 있다면 제거
                if (audioPlayer) {
                    URL.revokeObjectURL(audioPlayer.src); // 이전 URL 해제
                    audioPlayer.remove();
                }

                // 새 오디오 플레이어 생성
                audioPlayer = document.createElement('audio');
                audioPlayer.src = audioUrl;
                audioPlayer.controls = true;
                audioPlayer.style.width = '100%';
                audioPlayer.style.marginTop = '1rem';
                
                // 테스트 컨텐츠 영역에 추가
                const testContent = micTest.querySelector('.test-content');
                testContent.appendChild(audioPlayer);

                // 녹음 완료 상태 표시
                updateTestStatus('mic', 'success', '녹음이 완료되었습니다. 재생해서 들어보세요.');
                buttonText.textContent = '다시 녹음';
                buttonIcon.textContent = '🎙';

                // 모든 트랙 중지
                micStream.getTracks().forEach(track => track.stop());
                micStream = null;
                
                // 장치 테스트 상태 업데이트
                deviceTestStatus.mic = true;
                checkStartButtonStatus();
            };

            // 100ms마다 데이터 수집
            mediaRecorder.start(100);

            // 5초 후 자동 중지
            setTimeout(() => {
                if (mediaRecorder && mediaRecorder.state === 'recording') {
                    mediaRecorder.stop();
                }
            }, 5000);

        } catch (error) {
            console.error('Microphone test failed:', error);
            updateTestStatus('mic', 'error', '마이크 접근에 실패했습니다. 브라우저 설정을 확인해주세요.');
        }
    }

    function stopMicrophoneTest(success = false) {
        if (micAnimationFrame) {
            cancelAnimationFrame(micAnimationFrame);
            micAnimationFrame = null;
        }
        
        if (mediaRecorder && mediaRecorder.state === 'recording') {
            mediaRecorder.stop();
            mediaRecorder = null;
        }

        if (micStream) {
            micStream.getTracks().forEach(track => track.stop());
            micStream = null;
        }

        if (micAnalyser) {
            micAnalyser = null;
        }

        const levelBar = document.querySelector('.mic-level-bar');
        levelBar.style.width = '0%';

        const button = document.querySelector('#mic-test .test-button');
        const buttonText = button.querySelector('.button-text');
        const buttonIcon = button.querySelector('.button-icon');
        buttonText.textContent = '테스트 시작';
        buttonIcon.textContent = '▶';

        if (!success) {
            updateTestStatus('mic', 'default', '테스트 대기중...');
            // 이전 오디오 플레이어와 URL 제거
            if (audioPlayer) {
                URL.revokeObjectURL(audioPlayer.src);
                audioPlayer.remove();
                audioPlayer = null;
            }
            // 장치 테스트 상태 초기화
            deviceTestStatus.mic = false;
            checkStartButtonStatus();
        }
    }

    // 웹캠 테스트
    let webcamStream = null;
    let webcamTestTimeout = null;

    async function testWebcam() {
        const webcamTest = document.querySelector('#webcam-test');
        const preview = webcamTest.querySelector('#webcam-preview');
        const button = webcamTest.querySelector('.test-button');

        // 이미 테스트 중이면 중단
        if (webcamStream) {
            stopWebcamTest();
            return;
        }

        try {
            updateTestStatus('webcam', 'pending', '웹캠 테스트 중...');
            
            webcamStream = await navigator.mediaDevices.getUserMedia({ 
                video: { 
                    width: { ideal: 1280 },
                    height: { ideal: 720 },
                    facingMode: 'user'
                } 
            });

            preview.srcObject = webcamStream;
            preview.style.display = 'block';
            
            // 웹캠 가이드 표시
            const webcamGuide = document.querySelector('.webcam-guide');
            const guideBox = document.querySelector('.guide-box');
            if (webcamGuide) webcamGuide.style.display = 'block';
            if (guideBox) guideBox.style.display = 'block';

            // 웹캠 화질 확인을 위해 3초 후 자동 완료
            webcamTestTimeout = setTimeout(() => {
                if (webcamStream) {
                    // 장치 테스트 상태 업데이트
                    deviceTestStatus.webcam = true;
                    checkStartButtonStatus();
                    stopWebcamTest(true);
                }
            }, 3000);

        } catch (error) {
            console.error('Webcam test failed:', error);
            updateTestStatus('webcam', 'error', '웹캠 접근에 실패했습니다. 브라우저 설정을 확인해주세요.');
        }
    }

    function stopWebcamTest(success = false) {
        if (webcamTestTimeout) {
            clearTimeout(webcamTestTimeout);
            webcamTestTimeout = null;
        }

        if (webcamStream) {
            webcamStream.getTracks().forEach(track => track.stop());
            webcamStream = null;
        }

        const preview = document.querySelector('#webcam-preview');
        preview.srcObject = null;
        preview.style.display = 'none';
        
        // 웹캠 가이드 숨기기
        const webcamGuide = document.querySelector('.webcam-guide');
        const guideBox = document.querySelector('.guide-box');
        if (webcamGuide) webcamGuide.style.display = 'none';
        if (guideBox) guideBox.style.display = 'none';

        if (success) {
            updateTestStatus('webcam', 'success', '웹캠이 정상적으로 작동합니다.');
            deviceTestStatus.webcam = true;
        } else {
            updateTestStatus('webcam', 'default', '테스트 대기중...');
            deviceTestStatus.webcam = false;
        }
        checkStartButtonStatus();
    }

    // 네트워크 테스트
    let networkTestInProgress = false;

    async function testNetwork() {
        if (networkTestInProgress) {
            return;
        }

        networkTestInProgress = true;
        updateTestStatus('network', 'pending', '네트워크 테스트 중...');
        
        const latencyElement = document.getElementById('network-latency');
        const bandwidthElement = document.getElementById('network-bandwidth');
        
        try {
            // 웹소켓 연결 테스트
            const wsTest = new WebSocket(`ws://${window.location.host}/ws`);
            await new Promise((resolve, reject) => {
                wsTest.onopen = () => {
                    wsTest.close();
                    resolve();
                };
                wsTest.onerror = () => reject(new Error('WebSocket connection failed'));
                setTimeout(() => reject(new Error('WebSocket connection timeout')), 3000);
            });

            // 지연 시간 테스트
            const startTime = performance.now();
            const response = await fetch('/assets/js/landing.js');
            if (!response.ok) throw new Error('Failed to fetch test file');
            const endTime = performance.now();
            const latency = Math.round(endTime - startTime);
            
            // 대역폭 테스트 (서버의 static 파일 사용)
            const startBandwidth = performance.now();
            const bandwidthResponse = await fetch('/assets/js/landing.js');
            const blob = await bandwidthResponse.blob();
            const endBandwidth = performance.now();
            
            const fileSize = blob.size; // bytes
            const duration = (endBandwidth - startBandwidth) / 1000; // seconds
            const bandwidth = ((fileSize * 8) / duration) / 1000000; // Mbps

            latencyElement.textContent = `${latency}ms`;
            bandwidthElement.textContent = `${bandwidth.toFixed(1)} Mbps`;

            // 면접에 필요한 최소 네트워크 요구사항 기준 완화
            const isGoodConnection = latency < 1000 && bandwidth > 0.5;
            if (isGoodConnection) {
                updateTestStatus('network', 'success', '네트워크 상태가 양호합니다.');
            } else {
                updateTestStatus('network', 'error', '네트워크 상태가 불안정합니다. 더 안정적인 연결이 필요합니다.');
            }
        } catch (error) {
            console.error('Network test failed:', error);
            latencyElement.textContent = '-';
            bandwidthElement.textContent = '-';
            updateTestStatus('network', 'error', '네트워크 연결을 확인해주세요.');
        }

        networkTestInProgress = false;
    }

    // 테스트 버튼 이벤트 리스너
    testButtons.forEach(button => {
        button.addEventListener('click', () => {
            const device = button.dataset.device;
            switch (device) {
                case 'mic':
                    testMicrophone();
                    break;
                case 'webcam':
                    testWebcam();
                    break;
                case 'network':
                    testNetwork();
                    break;
            }
        });
    });

    // 페이지 전환 함수
    async function startInterview() {
        const overlay = document.querySelector('.page-transition-overlay');
        const transitionText = overlay.querySelector('.transition-text');
        
        // 오버레이 표시
        overlay.classList.add('active');
        
        try {
            // 장비 상태 최종 확인
            transitionText.textContent = '장비 상태 확인 중...';
            await checkDeviceStatus();
            
            // 서버 연결 확인
            transitionText.textContent = '서버 연결 확인 중...';
            await checkServerConnection();
            
            // 면접 페이지로 전환
            transitionText.textContent = '면접 페이지로 이동 중...';
            setTimeout(() => {
                window.location.href = '/interview';
            }, 1000);
            
        } catch (error) {
            console.error('Interview start failed:', error);
            overlay.classList.remove('active');
            alert('면접 시작 중 오류가 발생했습니다. 다시 시도해주세요.');
        }
    }

    // 장비 상태 확인
    async function checkDeviceStatus() {
        return new Promise((resolve, reject) => {
            // 모든 장비 테스트가 완료되었는지 확인
            const allDevicesTested = Object.values(deviceTestStatus).every(status => status);
            if (!allDevicesTested) {
                reject(new Error('장비 테스트가 완료되지 않았습니다.'));
                return;
            }

            // 권한 상태 재확인
            navigator.mediaDevices.getUserMedia({ audio: true, video: true })
                .then(stream => {
                    stream.getTracks().forEach(track => track.stop());
                    resolve();
                })
                .catch(error => {
                    reject(new Error('장비 접근 권한이 없습니다.'));
                });
        });
    }

    // 서버 연결 확인
    async function checkServerConnection() {
        return new Promise((resolve, reject) => {
            const ws = new WebSocket(`ws://${window.location.host}/ws`);
            
            ws.onopen = () => {
                ws.close();
                resolve();
            };
            
            ws.onerror = () => {
                reject(new Error('서버에 연결할 수 없습니다.'));
            };
            
            // 3초 타임아웃
            setTimeout(() => {
                if (ws.readyState !== WebSocket.OPEN) {
                    ws.close();
                    reject(new Error('서버 연결 시간이 초과되었습니다.'));
                }
            }, 3000);
        });
    }

    // 시작 버튼 클릭 이벤트
    startButton.addEventListener('click', startInterview);
});