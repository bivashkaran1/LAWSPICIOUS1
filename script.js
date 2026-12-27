(() => {
  const stage3d = document.getElementById('stage3d');
  const logoCard = document.getElementById('logoCard');
  const quillActor = document.getElementById('quillActor');
  const quillSlot = document.getElementById('quillSlot');
  const flourishPath = document.getElementById('flourishPath');
  const ruleLeft = document.getElementById('ruleLeft');
  const ruleRight = document.getElementById('ruleRight');
  const scalesLeft = document.getElementById('scalesLeft');
  const scalesRight = document.getElementById('scalesRight');
  const tagline = document.getElementById('tagline');
  const inkCanvas = document.getElementById('inkCanvas');
  const replayBtn = document.getElementById('replayBtn');
  const tiltBtn = document.getElementById('tiltBtn');

  const letters = Array.from(document.querySelectorAll('.wordmark-row .letter'));
  const refLetters = Array.from(
    document.querySelectorAll('.logo-reflection .ref-letter')
  );
  const refFlourishPath = document.getElementById('refFlourishPath');
  const refQuillSvg = document.getElementById('refQuillSvg');
  const refRuleLeft = document.getElementById('refRuleLeft');
  const refRuleRight = document.getElementById('refRuleRight');
  const refScalesLeft = document.getElementById('refScalesLeft');
  const refScalesRight = document.getElementById('refScalesRight');
  const refTagline = document.getElementById('refTagline');
  const taglineChars = Array.from(tagline.querySelectorAll('span'));
  const refTaglineChars = Array.from(refTagline.querySelectorAll('span'));
  const ctx = inkCanvas.getContext('2d');

  // Nib anchor inside .quill-actor SVG (viewBox 200x230, nib at 18, 214 -> 9%, 93.04%)
  const NIB_ANCHOR_X = 18 / 200;
  const NIB_ANCHOR_Y = 214 / 230;

  // Natural calligraphic stroke waypoints (normalized 0..1 inside each letter box)
  const LETTER_STROKES = {
    L: [
      [0.26, 0.14],
      [0.26, 0.86],
      [0.82, 0.86],
    ],
    A: [
      [0.16, 0.86],
      [0.5, 0.14],
      [0.84, 0.86],
      [0.3, 0.6],
      [0.7, 0.6],
    ],
    W: [
      [0.1, 0.16],
      [0.3, 0.86],
      [0.5, 0.34],
      [0.7, 0.86],
      [0.9, 0.16],
    ],
    S: [
      [0.78, 0.22],
      [0.5, 0.14],
      [0.22, 0.32],
      [0.5, 0.5],
      [0.8, 0.7],
      [0.5, 0.86],
      [0.2, 0.78],
    ],
    P: [
      [0.24, 0.86],
      [0.24, 0.14],
      [0.72, 0.18],
      [0.78, 0.38],
      [0.24, 0.54],
    ],
    C: [
      [0.82, 0.24],
      [0.52, 0.14],
      [0.2, 0.38],
      [0.2, 0.66],
      [0.52, 0.86],
      [0.84, 0.76],
    ],
    I: [
      [0.5, 0.14],
      [0.5, 0.86],
    ],
    O: [
      [0.5, 0.14],
      [0.18, 0.36],
      [0.18, 0.68],
      [0.5, 0.86],
      [0.82, 0.68],
      [0.82, 0.36],
      [0.5, 0.14],
    ],
    U: [
      [0.2, 0.16],
      [0.22, 0.72],
      [0.5, 0.86],
      [0.78, 0.72],
      [0.8, 0.16],
    ],
  };

  let animFrameId = null;
  let particleFrameId = null;
  let particles = [];
  let inkTrail = [];
  let lastCornerIndex = -1;
  let tiltEnabled = true;
  let targetTiltX = 0;
  let targetTiltY = 0;
  let currentTiltX = 0;
  let currentTiltY = 0;
  let animationFinished = false;

  const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);
  const easeInOutCubic = (t) =>
    t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  const lerp = (a, b, t) => a + (b - a) * t;
  const clamp = (v, min, max) => Math.max(min, Math.min(max, v));

  function resizeCanvas() {
    const rect = logoCard.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    inkCanvas.width = rect.width * dpr;
    inkCanvas.height = rect.height * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  // Sample a polyline at normalized progress t (0..1)
  function samplePolyline(pts, t) {
    if (pts.length === 1) return { x: pts[0].x, y: pts[0].y, dx: 1, dy: 0 };
    const totalSegs = pts.length - 1;
    const scaled = clamp(t, 0, 1) * totalSegs;
    const idx = Math.min(Math.floor(scaled), totalSegs - 1);
    const localT = scaled - idx;
    const a = pts[idx];
    const b = pts[idx + 1];
    return {
      x: lerp(a.x, b.x, localT),
      y: lerp(a.y, b.y, localT),
      dx: b.x - a.x,
      dy: b.y - a.y,
    };
  }

  function measureTargets() {
    const cardRect = logoCard.getBoundingClientRect();
    const quillRect = quillActor.getBoundingClientRect();
    const nibOffsetX = quillRect.width * NIB_ANCHOR_X;
    const nibOffsetY = quillRect.height * NIB_ANCHOR_Y;

    const letterTargets = letters.map((el, i) => {
      const r = el.getBoundingClientRect();
      const ch = el.dataset.letter;
      const normPts = LETTER_STROKES[ch] || [
        [0.2, 0.2],
        [0.8, 0.8],
      ];
      const strokePts = normPts.map(([nx, ny]) => ({
        x: r.left - cardRect.left + r.width * nx,
        y: r.top - cardRect.top + r.height * ny,
      }));
      return {
        el,
        refEl: refLetters[i] || null,
        strokePts,
        cx: r.left - cardRect.left + r.width * 0.5,
        cy: r.top - cardRect.top + r.height * 0.5,
        started: false,
        finished: false,
      };
    });

    const slotRect = quillSlot.getBoundingClientRect();
    const restPoint = {
      x: slotRect.left - cardRect.left + slotRect.width * 0.16,
      y: slotRect.bottom - cardRect.top - slotRect.height * 0.04,
    };

    return { cardRect, nibOffsetX, nibOffsetY, letterTargets, restPoint };
  }

  // Pick a random corner / off-screen direction for the feather entrance every run
  function pickRandomEntrance(firstStart, cardRect) {
    const w = Math.max(window.innerWidth, cardRect.width);
    const h = Math.max(window.innerHeight, cardRect.height);
    const corners = [
      // Top-Left corner
      {
        x: firstStart.x - w * 0.38,
        y: firstStart.y - h * 0.42,
        z: 260,
        rotX: 28,
        rotY: -46,
        rotZ: -26,
        arcY: 42,
      },
      // Top-Right corner
      {
        x: cardRect.width + w * 0.28,
        y: firstStart.y - h * 0.4,
        z: 280,
        rotX: 24,
        rotY: 48,
        rotZ: 28,
        arcY: 56,
      },
      // Bottom-Left corner
      {
        x: firstStart.x - w * 0.36,
        y: firstStart.y + h * 0.38,
        z: 230,
        rotX: -30,
        rotY: -42,
        rotZ: 24,
        arcY: -36,
      },
      // Bottom-Right corner
      {
        x: cardRect.width + w * 0.3,
        y: firstStart.y + h * 0.36,
        z: 250,
        rotX: -26,
        rotY: 44,
        rotZ: -32,
        arcY: -42,
      },
      // Top-Center high swoop
      {
        x: cardRect.width * 0.5,
        y: firstStart.y - h * 0.48,
        z: 310,
        rotX: 38,
        rotY: 12,
        rotZ: -14,
        arcY: 28,
      },
      // Far Right mid-air sweep
      {
        x: cardRect.width + w * 0.35,
        y: firstStart.y - 40,
        z: 220,
        rotX: 16,
        rotY: 54,
        rotZ: 18,
        arcY: 64,
      },
    ];

    let idx = Math.floor(Math.random() * corners.length);
    if (idx === lastCornerIndex) {
      idx = (idx + 1 + Math.floor(Math.random() * (corners.length - 1))) % corners.length;
    }
    lastCornerIndex = idx;
    return corners[idx];
  }

  function setQuillTransform(nibX, nibY, nibOffsetX, nibOffsetY, opts = {}) {
    const {
      z = 36,
      rotZ = 0,
      rotX = 0,
      rotY = 0,
      scale = 1,
      opacity = 1,
    } = opts;

    const tx = nibX - nibOffsetX;
    const ty = nibY - nibOffsetY;

    quillActor.style.opacity = opacity;
    quillActor.style.transform = `translate3d(${tx.toFixed(2)}px, ${ty.toFixed(
      2
    )}px, ${z.toFixed(2)}px) rotateX(${rotX.toFixed(2)}deg) rotateY(${rotY.toFixed(
      2
    )}deg) rotateZ(${rotZ.toFixed(2)}deg) scale(${scale.toFixed(3)})`;
  }

  function spawnInkParticles(x, y, count = 3) {
    for (let i = 0; i < count; i++) {
      const angle = Math.random() * Math.PI * 2;
      const speed = 0.35 + Math.random() * 1.1;
      particles.push({
        x,
        y,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed - 0.35,
        radius: 0.9 + Math.random() * 1.5,
        alpha: 0.72,
        decay: 0.024 + Math.random() * 0.02,
        color: Math.random() > 0.3 ? '36, 26, 40' : '184, 152, 107',
      });
    }
  }

  function pushTrailPoint(x, y, penDown) {
    inkTrail.push({ x, y, penDown, alpha: 0.75 });
    if (inkTrail.length > 65) inkTrail.shift();
  }

  function updateCanvasAndParallax() {
    ctx.clearRect(0, 0, inkCanvas.width, inkCanvas.height);

    // Draw fading calligraphic wet-ink ribbon
    for (let i = 1; i < inkTrail.length; i++) {
      const prev = inkTrail[i - 1];
      const curr = inkTrail[i];
      curr.alpha *= 0.94;
      if (!curr.penDown || !prev.penDown || curr.alpha < 0.03) continue;

      ctx.beginPath();
      ctx.moveTo(prev.x, prev.y);
      ctx.lineTo(curr.x, curr.y);
      ctx.strokeStyle = `rgba(38, 28, 42, ${curr.alpha.toFixed(3)})`;
      ctx.lineWidth = 2.6 * curr.alpha + 0.6;
      ctx.lineCap = 'round';
      ctx.stroke();
    }

    // Draw ink shimmer particles
    for (let i = particles.length - 1; i >= 0; i--) {
      const p = particles[i];
      p.x += p.vx;
      p.y += p.vy;
      p.vy += 0.02;
      p.alpha -= p.decay;

      if (p.alpha <= 0) {
        particles.splice(i, 1);
        continue;
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, p.radius, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${p.color}, ${p.alpha.toFixed(3)})`;
      ctx.fill();
    }

    // Smooth 3D stage parallax
    if (tiltEnabled) {
      currentTiltX = lerp(currentTiltX, targetTiltX, 0.08);
      currentTiltY = lerp(currentTiltY, targetTiltY, 0.08);
    } else {
      currentTiltX = lerp(currentTiltX, 0, 0.1);
      currentTiltY = lerp(currentTiltY, 0, 0.1);
    }
    stage3d.style.transform = `rotateX(${currentTiltX.toFixed(
      2
    )}deg) rotateY(${currentTiltY.toFixed(2)}deg)`;

    particleFrameId = requestAnimationFrame(updateCanvasAndParallax);
  }

  function resetAll() {
    if (animFrameId) cancelAnimationFrame(animFrameId);
    animationFinished = false;
    particles = [];
    inkTrail = [];

    quillActor.classList.remove('settled');
    quillActor.style.opacity = '0';

    letters.forEach((el, i) => {
      el.classList.remove('writing', 'written');
      el.style.clipPath = 'inset(0 100% 0 0)';
      if (refLetters[i]) {
        refLetters[i].classList.remove('writing', 'written');
        refLetters[i].style.clipPath = 'inset(0 100% 0 0)';
      }
    });

    flourishPath.classList.remove('drawn');
    refFlourishPath.classList.remove('drawn');
    refQuillSvg.classList.remove('visible');
    ruleLeft.classList.remove('visible');
    ruleRight.classList.remove('visible');
    refRuleLeft.classList.remove('visible');
    refRuleRight.classList.remove('visible');
    scalesLeft.classList.remove('visible');
    scalesRight.classList.remove('visible');
    refScalesLeft.classList.remove('visible');
    refScalesRight.classList.remove('visible');
    tagline.classList.remove('visible');
    refTagline.classList.remove('visible');
    taglineChars.forEach((ch, idx) => {
      ch.style.transitionDelay = '0ms';
      if (refTaglineChars[idx]) refTaglineChars[idx].style.transitionDelay = '0ms';
    });
  }

  function revealSubtitle() {
    ruleLeft.classList.add('visible');
    ruleRight.classList.add('visible');
    refRuleLeft.classList.add('visible');
    refRuleRight.classList.add('visible');

    setTimeout(() => {
      scalesLeft.classList.add('visible');
      scalesRight.classList.add('visible');
      refScalesLeft.classList.add('visible');
      refScalesRight.classList.add('visible');
    }, 180);

    setTimeout(() => {
      taglineChars.forEach((ch, idx) => {
        ch.style.transitionDelay = `${idx * 30}ms`;
        if (refTaglineChars[idx]) {
          refTaglineChars[idx].style.transitionDelay = `${idx * 30}ms`;
        }
      });
      tagline.classList.add('visible');
      refTagline.classList.add('visible');
    }, 260);
  }

  function runAnimation() {
    resetAll();
    resizeCanvas();

    const { cardRect, nibOffsetX, nibOffsetY, letterTargets, restPoint } =
      measureTargets();

    // Timeline durations (ms)
    const T_ENTER = 860;
    const T_PER_LETTER = 340; // ~340ms per letter (natural calligraphy pace)
    const T_GAP_JUMP = 260; // extra arc over center quill slot between P and C
    const T_WRITE_TOTAL = letterTargets.length * T_PER_LETTER + T_GAP_JUMP;
    const T_RETURN = 900;
    const T_FLOURISH = 560;

    const firstStart = letterTargets[0].strokePts[0];
    const lastPts = letterTargets[letterTargets.length - 1].strokePts;
    const lastEnd = lastPts[lastPts.length - 1];
    const entrance = pickRandomEntrance(firstStart, cardRect);

    let startTime = null;
    let flourishTriggered = false;
    let subtitleTriggered = false;
    let lastParticleTime = 0;

    function tick(now) {
      if (!startTime) startTime = now;
      const elapsed = now - startTime;

      // 1. Feather Entrance (swoops in from a random corner in 3D space to start of 'L')
      if (elapsed < T_ENTER) {
        const t = easeOutCubic(elapsed / T_ENTER);
        const x = lerp(entrance.x, firstStart.x, t);
        const y =
          lerp(entrance.y, firstStart.y, t) -
          Math.sin(t * Math.PI) * entrance.arcY;
        const z = lerp(entrance.z, 34, t);
        const rotY = lerp(entrance.rotY, 6, t);
        const rotX = lerp(entrance.rotX, 4, t);
        const rotZ = lerp(entrance.rotZ, -4, t);
        const scale = lerp(1.3, 1.0, t);

        setQuillTransform(x, y, nibOffsetX, nibOffsetY, {
          z,
          rotX,
          rotY,
          rotZ,
          scale,
          opacity: clamp(t * 2.2, 0, 1),
        });
      }
      // 2. Natural Handwriting across LAWSP and CIOUS
      else if (elapsed < T_ENTER + T_WRITE_TOTAL) {
        const wElapsed = elapsed - T_ENTER;
        const leftCount = 5; // L A W S P
        const leftDuration = leftCount * T_PER_LETTER;

        let x, y, z, rotZ, rotY;
        let penDown = true;

        if (wElapsed >= leftDuration && wElapsed < leftDuration + T_GAP_JUMP) {
          // Graceful arc over the center quill slot from 'P' end to 'C' start
          penDown = false;
          const t = easeInOutCubic((wElapsed - leftDuration) / T_GAP_JUMP);
          const pPts = letterTargets[4].strokePts;
          const pEnd = pPts[pPts.length - 1];
          const cStart = letterTargets[5].strokePts[0];

          x = lerp(pEnd.x, cStart.x, t);
          y = lerp(pEnd.y, cStart.y, t) - Math.sin(t * Math.PI) * 44;
          z = 36 + Math.sin(t * Math.PI) * 38;
          rotZ = -Math.sin(t * Math.PI) * 12;
          rotY = 6 + Math.sin(t * Math.PI) * 14;
        } else {
          const adjElapsed =
            wElapsed < leftDuration ? wElapsed : wElapsed - T_GAP_JUMP;
          const idx = Math.min(
            Math.floor(adjElapsed / T_PER_LETTER),
            letterTargets.length - 1
          );
          const lt = clamp(
            (adjElapsed - idx * T_PER_LETTER) / T_PER_LETTER,
            0,
            1
          );

          // 82% of per-letter time writing its stroke, 18% lifting to next letter
          const writeRatio = 0.82;
          const target = letterTargets[idx];

          if (lt <= writeRatio || idx === letterTargets.length - 1) {
            const st = easeInOutCubic(clamp(lt / writeRatio, 0, 1));
            const pos = samplePolyline(target.strokePts, st);
            x = pos.x;
            y = pos.y;
            z = 34;

            // Tilt quill subtly into the direction of the stroke
            rotZ = clamp(pos.dx * 0.14, -10, 10);
            rotY = clamp(pos.dy * 0.1, -8, 8) + 4;

            if (!target.started) {
              target.started = true;
              target.el.classList.add('writing');
              if (target.refEl) target.refEl.classList.add('writing');
            }
            const revealPct = clamp(st * 100, 0, 100);
            const clip = `inset(0 ${(100 - revealPct).toFixed(1)}% 0 0)`;
            target.el.style.clipPath = clip;
            if (target.refEl) target.refEl.style.clipPath = clip;

            if (st >= 0.96 && !target.finished) {
              target.finished = true;
              target.el.style.clipPath = 'inset(0 0% 0 0)';
              target.el.classList.add('written');
              if (target.refEl) {
                target.refEl.style.clipPath = 'inset(0 0% 0 0)';
                target.refEl.classList.add('written');
              }
              spawnInkParticles(x, y, 5);
            }
          } else {
            // Brief pen lift transitioning from current letter end to next letter start
            penDown = false;
            if (!target.finished) {
              target.finished = true;
              target.el.style.clipPath = 'inset(0 0% 0 0)';
              target.el.classList.add('written');
              if (target.refEl) {
                target.refEl.style.clipPath = 'inset(0 0% 0 0)';
                target.refEl.classList.add('written');
              }
            }
            const liftT = easeInOutCubic((lt - writeRatio) / (1 - writeRatio));
            const currEnd = target.strokePts[target.strokePts.length - 1];
            const nextStart = letterTargets[idx + 1].strokePts[0];

            x = lerp(currEnd.x, nextStart.x, liftT);
            y = lerp(currEnd.y, nextStart.y, liftT) - Math.sin(liftT * Math.PI) * 16;
            z = 34 + Math.sin(liftT * Math.PI) * 18;
            rotZ = -4;
            rotY = 8;
          }
        }

        pushTrailPoint(x, y, penDown);
        if (penDown && now - lastParticleTime > 42) {
          spawnInkParticles(x, y, 1);
          lastParticleTime = now;
        }

        setQuillTransform(x, y, nibOffsetX, nibOffsetY, {
          z,
          rotX: 4,
          rotY,
          rotZ,
          scale: 1,
          opacity: 1,
        });
      }
      // 3. Return from 'S' to its own resting position ('I' slot)
      else if (elapsed < T_ENTER + T_WRITE_TOTAL + T_RETURN) {
        const lastTarget = letterTargets[letterTargets.length - 1];
        if (!lastTarget.finished) {
          lastTarget.finished = true;
          lastTarget.el.style.clipPath = 'inset(0 0% 0 0)';
          lastTarget.el.classList.add('written');
          if (lastTarget.refEl) {
            lastTarget.refEl.style.clipPath = 'inset(0 0% 0 0)';
            lastTarget.refEl.classList.add('written');
          }
        }

        const t = easeInOutCubic(
          (elapsed - T_ENTER - T_WRITE_TOTAL) / T_RETURN
        );
        const x = lerp(lastEnd.x, restPoint.x, t);
        const y = lerp(lastEnd.y, restPoint.y, t) - Math.sin(t * Math.PI) * 68;
        const z = 36 + Math.sin(t * Math.PI) * 58;
        const rotZ = lerp(-4, 0, t) - Math.sin(t * Math.PI) * 15;
        const rotY = lerp(6, 0, t) + Math.sin(t * Math.PI) * 18;

        setQuillTransform(x, y, nibOffsetX, nibOffsetY, {
          z,
          rotX: lerp(4, 0, t),
          rotY,
          rotZ,
          scale: 1,
          opacity: 1,
        });
      }
      // 4. Draw curly flourish underneath & settle into own position
      else if (elapsed < T_ENTER + T_WRITE_TOTAL + T_RETURN + T_FLOURISH) {
        const t =
          (elapsed - T_ENTER - T_WRITE_TOTAL - T_RETURN) / T_FLOURISH;

        if (!flourishTriggered) {
          flourishTriggered = true;
          flourishPath.classList.add('drawn');
          refFlourishPath.classList.add('drawn');
        }

        const x = restPoint.x + Math.sin(t * Math.PI * 2) * 14 * (1 - t);
        const y = restPoint.y + Math.sin(t * Math.PI) * 5 * (1 - t);
        const z = lerp(34, 42, easeOutCubic(t));

        pushTrailPoint(x, y, true);
        if (now - lastParticleTime > 45) {
          spawnInkParticles(x + 10, y + 6, 2);
          lastParticleTime = now;
        }

        setQuillTransform(x, y, nibOffsetX, nibOffsetY, {
          z,
          rotX: 0,
          rotY: 0,
          rotZ: Math.sin(t * Math.PI) * -4,
          scale: 1,
          opacity: 1,
        });
      }
      // 5. Settled in own position! Reveal subtitle & start 3D idle float
      else {
        setQuillTransform(restPoint.x, restPoint.y, nibOffsetX, nibOffsetY, {
          z: 42,
          rotX: 0,
          rotY: 0,
          rotZ: 0,
          scale: 1,
          opacity: 1,
        });

        if (!subtitleTriggered) {
          subtitleTriggered = true;
          quillActor.classList.add('settled');
          refQuillSvg.classList.add('visible');
          revealSubtitle();
          animationFinished = true;
        }
        return;
      }

      animFrameId = requestAnimationFrame(tick);
    }

    animFrameId = requestAnimationFrame(tick);
  }

  window.addEventListener('mousemove', (e) => {
    if (!tiltEnabled) return;
    const nx = (e.clientX / window.innerWidth - 0.5) * 2;
    const ny = (e.clientY / window.innerHeight - 0.5) * 2;
    targetTiltY = nx * 12;
    targetTiltX = -ny * 9;
  });

  window.addEventListener('mouseleave', () => {
    targetTiltX = 0;
    targetTiltY = 0;
  });

  window.addEventListener('resize', () => {
    resizeCanvas();
    if (animationFinished) {
      const { nibOffsetX, nibOffsetY, restPoint } = measureTargets();
      setQuillTransform(restPoint.x, restPoint.y, nibOffsetX, nibOffsetY, {
        z: 42,
        rotX: 0,
        rotY: 0,
        rotZ: 0,
        scale: 1,
        opacity: 1,
      });
    }
  });

  replayBtn.addEventListener('click', () => {
    runAnimation();
  });

  tiltBtn.addEventListener('click', () => {
    tiltEnabled = !tiltEnabled;
    tiltBtn.classList.toggle('active', tiltEnabled);
    tiltBtn.querySelector('span').textContent = tiltEnabled
      ? '3D Tilt: On'
      : '3D Tilt: Off';
  });

  document.fonts.ready.then(() => {
    particleFrameId = requestAnimationFrame(updateCanvasAndParallax);
    runAnimation();
  });
})();
