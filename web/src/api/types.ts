// The shapes both sides of the API build to. The server's pydantic models match them.

interface TrackStats { playCount: number; skipCount: number; score: number | null;
  rating: number | null;            // 0 to 10, in half stars
  firstPlayed: number | null; lastPlayed: number | null }
interface Track { id: number; title: string; artist: string; albumArtist: string;
  album: string; year: number | null; genre: string; composer: string;
  trackNo: number | null; discNo: number | null; lengthMs: number;
  codec: string; bitrate: number | null; missing: boolean; stats: TrackStats }
interface AlbumRef { album: string; albumArtist: string; year: number | null;
  trackCount: number; coverTrackId: number }
interface PlayEvent { id: string; trackId: number; kind: 'play' | 'skip';
  fraction: number; at: number; startedAt?: number }
interface Profile { id: number; name: string; color: string; settings: ProfileSettings }
interface ProfileSettings { moodbarStyle: 'normal' | 'angry' | 'frozen' | 'happy' | 'system' }

interface Station { id: number; name: string; kind: 'mp3' | 'aac' | 'other';
  bitrate: number | null }           // kbps
type RadioProblem = 'no_answer' | 'not_a_stream' | 'too_many'
/** What a station plays now, or why it does not. */
interface RadioNow { title: string | null; problem: RadioProblem | null }

export type { AlbumRef, PlayEvent, Profile, ProfileSettings, RadioNow, RadioProblem, Station, Track, TrackStats }
