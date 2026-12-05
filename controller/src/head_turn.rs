//! An optional cooperative head gesture. This is not a validated presentation-attack detector.
use std::time::Duration;

#[derive(Default)]
pub struct HeadTurn {
    phase: u8,
    since: Option<Duration>,
}

impl HeadTurn {
    // Dlib's five landmarks are two corners on each eye followed by the nose.
    // Project the nose onto the eye baseline to make the score invariant to
    // translation, scale and in-plane rotation. Invalid/tiny eye spans reset the gesture.
    pub fn update(&mut self, points: &[i32; 10], elapsed: Duration) -> bool {
        let eye = |i| {
            let x = (f64::from(points[i]) + f64::from(points[i + 2])) * 0.5;
            let y = (f64::from(points[i + 1]) + f64::from(points[i + 3])) * 0.5;
            (x, y)
        };
        let (ax, ay) = eye(0usize);
        let (bx, by) = eye(4usize);
        let dx = bx - ax;
        let dy = by - ay;
        let span = dx * dx + dy * dy;
        if span < 64.0 {
            *self = Self::default();
            return false;
        }
        let position =
            ((f64::from(points[8]) - ax) * dx + (f64::from(points[9]) - ay) * dy) / span - 0.5;
        let target = match self.phase {
            0 | 2 => position.abs() <= 0.12,
            1 => (0.24..=0.85).contains(&position.abs()),
            _ => return false,
        };
        if !target {
            self.since = None;
            return false;
        }
        let since = *self.since.get_or_insert(elapsed);
        // Each phase needs at least two samples separated in time.
        if elapsed.saturating_sub(since) < Duration::from_millis(90) {
            return false;
        }
        self.phase += 1;
        self.since = None;
        self.phase == 3
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn frame(nose: i32) -> [i32; 10] {
        [0, 0, 4, 0, 40, 0, 44, 0, nose, 18]
    }
    #[test]
    fn center_turn_center_on_continuously_matched_frames() {
        for side in [8, 36] {
            let mut gate = HeadTurn::default();
            for (i, n) in [22, 22, side, side, 22, 22].into_iter().enumerate() {
                assert_eq!(
                    gate.update(&frame(n), Duration::from_millis(110 * i as u64)),
                    i == 5
                );
            }
        }
    }
    #[test]
    fn static_and_one_frame_jitter_do_not_qualify() {
        let mut gate = HeadTurn::default();
        for (i, n) in [22, 22, 22, 22, 36, 22, 22].into_iter().enumerate() {
            assert!(!gate.update(&frame(n), Duration::from_millis(110 * i as u64)));
        }
        assert!(!gate.update(&[0; 10], Duration::from_secs(1)));
        assert_eq!(gate.phase, 0);
    }
}
